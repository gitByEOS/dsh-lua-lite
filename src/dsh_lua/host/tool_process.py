"""调用级许可和文件事务；常驻进程不拥有宿主能力。"""

import asyncio
from contextlib import nullcontext
from contextvars import ContextVar
import os
from uuid import uuid4
from weakref import WeakValueDictionary

from dsh_lua.api import MAX_CONTEXT, ApplicationError
from dsh_lua.host.image_input import read_image
from dsh_lua.host.tool_ipc import packet, unpack
from dsh_lua.host.tool_modules import EXPORT_NAME, module_snapshot
from dsh_lua.host.tool_pool import ToolPool
from dsh_lua.host.workspace_files import WorkspaceFiles, failure, path_parts


FILE_TOOLS = {"create_file", "read_file", "edit_file", "read_image", "glob", "grep", "read_skill"}
SEARCH_TOOLS = {"glob", "grep"}
_identity = ContextVar("dsh_lua_file_identity", default=None)
_access = ContextVar("dsh_lua_tool_access", default=None)


class CommittedToolResult(Exception):
    """已发布结果仍交付，但未完成协议的进程不可复用。"""

    def __init__(self, result):
        self.result = result


class ToolProcesses:
    def __init__(self, workspace, permission_mode, *, max_parallel_tool_calls=10, tool_modules=None):
        if permission_mode not in ("read-only", "workspace-write", "danger-full-access"):
            raise ApplicationError("invalid_permission_mode")
        if type(max_parallel_tool_calls) is not int or not 1 <= max_parallel_tool_calls <= MAX_CONTEXT:
            raise ApplicationError("invalid_max_parallel_tool_calls")
        self.modules = module_snapshot({} if tool_modules is None else tool_modules)
        self.max_parallel_tool_calls = max_parallel_tool_calls
        self.pool = ToolPool(max_parallel_tool_calls, self.modules)
        self.capability_slots = asyncio.Semaphore(max_parallel_tool_calls)
        self.root = None
        self.permission_mode = permission_mode
        self._locks = WeakValueDictionary()
        self._jobs = set()
        self._closing = None
        if workspace is not None:
            try:
                self.root = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except OSError as error:
                raise ApplicationError("invalid_workspace") from error
        self.files = WorkspaceFiles(self.root)

    async def _close(self):
        jobs = tuple(self._jobs)
        for job in jobs:
            job.cancel()
        try:
            if jobs:
                await asyncio.gather(*jobs, return_exceptions=True)
            await self.pool.aclose()
        finally:
            if self.root is not None:
                os.close(self.root)
                self.root = None
                self.files.root = None

    async def aclose(self):
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await asyncio.shield(self._closing)

    def capabilities(self):
        if self.root is None:
            return {}
        capabilities = {"read_file": "read", "read_image": "read",
                        "glob": "read", "grep": "read", "read_skill": "read"}
        if self.permission_mode in ("workspace-write", "danger-full-access"):
            capabilities.update(create_file="write", edit_file="write")
        return capabilities

    def capability(self, operation, arguments):
        if not self.capabilities().get(operation) or operation == "edit_file":
            return failure("permission_denied")
        if type(arguments) is not dict:
            return failure("invalid_tool_arguments")
        if operation in SEARCH_TOOLS:
            return self.files.execute(operation, arguments)
        if operation == "read_image":
            path = arguments.get("file_path")
            if set(arguments) != {"file_path"} or path_parts(path) is None:
                return failure("invalid_tool_arguments")
            try:
                image = read_image(path, root=self.root, is_private=True)
            except ApplicationError:
                return failure("invalid_image")
            return {"state": "succeeded", "value": {"images": [image.payload()]}}
        return self.files.execute(operation, arguments)

    async def apply(self, operation, arguments):
        if operation == "replace_file":
            return self.files.execute(operation, arguments, identity=_identity.get())
        return self.capability(operation, arguments)

    async def _apply(self, operation, arguments, identity=None):
        async with self.capability_slots:
            access = _access.get()
            if access is not None and not access(operation):
                return failure("permission_denied")
            token = _identity.set(identity)
            try:
                return await self.apply(operation, arguments)
            finally:
                _identity.reset(token)

    async def _worker_operation(self, transaction, call):
        operation, arguments = call["operation"], call["arguments"]
        request = transaction["request"]
        if request["name"] not in FILE_TOOLS:
            return failure("permission_denied")
        is_edit = request["name"] == "edit_file"
        if request["name"] in SEARCH_TOOLS:
            field = "pattern"
        elif request["name"] == "read_image":
            field = "file_path"
        else:
            field = "name"
        if type(arguments) is not dict or arguments.get(field) != request["arguments"].get(field):
            return failure("invalid_worker_request")
        if is_edit and operation == "read_file" and transaction["phase"] == "start":
            transaction["phase"] = "read"
            try:
                transaction["identity"] = self.files.identity(arguments["name"])
            except OSError:
                return failure("file_not_available")
            result = await self._apply(operation, arguments)
            transaction["read"] = result
            return result
        if is_edit and operation == "replace_file" and transaction["phase"] == "read":
            transaction["phase"] = "written"
            read = transaction.get("read", {})
            digest = request["arguments"].get("expected_sha256")
            if (read.get("state") != "succeeded" or read["value"]["sha256"] != digest
                    or arguments.get("expected_sha256") != digest):
                return failure("file_changed")
            return await self._apply(operation, arguments, transaction["identity"])
        if not is_edit and operation == request["name"] and transaction["phase"] == "start":
            transaction["phase"] = "done"
            return await self._apply(operation, arguments)
        return failure("invalid_worker_request")

    async def _exchange(self, process, request, operation):
        call_id = uuid4().hex
        process.stdin.write(packet({"kind": "call", "call_id": call_id, "request": request}))
        await process.stdin.drain()
        transaction = {"request": request, "phase": "start"}
        committed = None
        try:
            for _ in range(3):
                call = unpack(await process.stdout.readline())
                if call.get("call_id") != call_id:
                    raise ValueError("工具消息不属于当前调用")
                if set(call) == {"kind", "call_id", "result"} and call["kind"] == "result":
                    result = call["result"]
                    if type(result) is not dict or result.get("state") not in ("succeeded", "failed"):
                        raise ValueError("工具结果缺少结算状态")
                    process.stdin.write(packet({"kind": "acknowledge", "call_id": call_id}))
                    await process.stdin.drain()
                    if unpack(await process.stdout.readline()) != {"kind": "settled", "call_id": call_id}:
                        raise ValueError("工具结算边界无效")
                    images = transaction.get("images")
                    if images is not None and result == transaction.get("public_result"):
                        result = {**result, "images": images}
                    return result
                if set(call) != {"kind", "call_id", "operation", "arguments"} or call["kind"] != "operation":
                    raise ValueError("工具能力请求无效")
                response = await self._worker_operation(transaction, call)
                if operation == "read_image" and response["state"] == "succeeded":
                    transaction["images"] = response["value"]["images"]
                    summaries = [{key: image[key] for key in ("media_type", "size_bytes", "sha256")} for image in transaction["images"]]
                    response = {"state": "succeeded", "value": {"images": summaries}}
                    transaction["public_result"] = response
                if call["operation"] in ("create_file", "replace_file") and response["state"] == "succeeded":
                    committed = response
                process.stdin.write(packet({"kind": "response", "call_id": call_id, "result": response}))
                await process.stdin.drain()
            raise ValueError("工具能力请求超限")
        except (asyncio.CancelledError, OSError, ValueError, TypeError, KeyError, RecursionError):
            # 已发布写入交付原结果；异常穿过池租约，确保该进程先被回收。
            if committed is not None:
                raise CommittedToolResult(committed) from None
            raise

    def _check_request(self, request):
        name, executor, arguments = request["name"], request["executor"], request["arguments"]
        if type(name) is not str or type(executor) is not dict or type(arguments) is not dict:
            raise ValueError("工具请求必须是记录")
        module, export = executor["module"], executor["export"]
        if type(module) is not str or module not in self.modules or type(export) is not str or EXPORT_NAME.fullmatch(export) is None:
            raise ValueError("工具执行入口无效")
        if name in FILE_TOOLS and not self.capabilities().get(name):
            raise ApplicationError("permission_denied")
        return name

    async def _run(self, request, timing):
        operation = self._check_request(request)
        lock = nullcontext()
        if operation in FILE_TOOLS and operation not in SEARCH_TOOLS:
            arguments = request["arguments"]
            field = "file_path" if operation == "read_image" else "name"
            value = arguments.get(field)
            allowed = path_parts(value) is not None
            if not allowed:
                return failure("invalid_tool_arguments")
            lock = self._locks.setdefault(arguments[field], asyncio.Lock())
        async with lock:
            async with self.pool.lease() as process:
                with timing:
                    async with asyncio.timeout(10):
                        return await self._exchange(process, request, operation)

    async def run_scoped(self, request, timing, access):
        token = _access.set(access)
        try:
            if not access(request.get("name")):
                return failure("permission_denied")
            return await self.run(request, timing)
        finally:
            _access.reset(token)

    async def run(self, request, timing):
        if self._closing is not None:
            return failure("tool_pool_closed")
        job = asyncio.current_task()
        self._jobs.add(job)
        try:
            return await self._run(request, timing)
        except CommittedToolResult as outcome:
            return outcome.result
        except TimeoutError:
            return failure("worker_timeout")
        except ApplicationError as error:
            return failure(error.code)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return failure("worker_failed")
        finally:
            self._jobs.discard(job)
