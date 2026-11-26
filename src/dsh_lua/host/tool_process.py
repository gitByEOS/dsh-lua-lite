"""一次调用进程与宿主文件能力；模型数据不会成为可执行代码。"""

import asyncio
import json
import os
from pathlib import Path
import sys
from weakref import WeakValueDictionary

import lupa

from dsh_lua.api import ApplicationError
from dsh_lua.host.image_input import read_image
from dsh_lua.host.workspace_files import LIMIT, WorkspaceFiles, basename, failure


TARGETS = {
    ("tools.workspace", "preview"): "preview_text",
    ("tools.workspace", "create"): "create_file",
    ("tools.workspace", "read"): "read_file",
    ("tools.workspace", "edit"): "edit_file",
    ("tools.workspace", "image"): "read_image",
}
ROOT = Path(__file__).resolve().parents[2]


def packet(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode() + b"\n"


class ToolProcesses:
    def __init__(self, workspace, permission_mode):
        if permission_mode not in ("read-only", "workspace-write"):
            raise ApplicationError("invalid_permission_mode")
        self.slots = asyncio.Semaphore(2)
        self.root = None
        self.permission_mode = permission_mode
        self._locks = WeakValueDictionary()
        if workspace is not None:
            try:
                self.root = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except OSError as error:
                raise ApplicationError("invalid_workspace") from error
        self.files = WorkspaceFiles(self.root)

    def close(self):
        if self.root is not None:
            os.close(self.root)
            self.root = None
            self.files.root = None

    def capabilities(self):
        if self.root is None:
            return {}
        capabilities = {"preview_text": "read", "read_file": "read", "read_image": "read"}
        if self.permission_mode == "workspace-write":
            capabilities.update(create_file="write", edit_file="write")
        return capabilities

    def capability(self, operation, arguments):
        if not self.capabilities().get(operation) or operation == "edit_file":
            return failure("permission_denied")
        if type(arguments) is not dict:
            return failure("invalid_tool_arguments")
        if operation == "read_image":
            path = arguments.get("file_path")
            if set(arguments) != {"file_path"} or not basename(path):
                return failure("invalid_tool_arguments")
            try:
                image = read_image(path, root=self.root, is_private=True)
            except ApplicationError:
                return failure("invalid_image")
            return {"state": "succeeded", "value": {"images": [image.payload()]}}
        target = "read_file" if operation == "preview_text" else operation
        outcome = self.files.execute(target, arguments)
        if operation == "preview_text" and outcome["state"] == "succeeded":
            outcome["value"].pop("sha256")
        return outcome

    async def _worker_operation(self, transaction, call):
        operation, arguments = call["operation"], call["arguments"]
        request = transaction["request"]
        is_edit = request["name"] == "edit_file"
        field = "file_path" if request["name"] == "read_image" else "name"
        if type(arguments) is not dict or arguments.get(field) != request["arguments"][field]:
            return failure("invalid_worker_request")
        if is_edit and operation == "read_file" and transaction["phase"] == "start":
            transaction["phase"] = "read"
            try:
                transaction["identity"] = self.files.identity(arguments["name"])
            except OSError:
                return failure("file_not_available")
            result = await self.apply(operation, arguments)
            transaction["read"] = result
            return result
        if is_edit and operation == "replace_file" and transaction["phase"] == "read":
            transaction["phase"] = "written"
            read = transaction.get("read", {})
            digest = request["arguments"].get("expected_sha256")
            if (read.get("state") != "succeeded" or read["value"]["sha256"] != digest
                    or arguments.get("expected_sha256") != digest):
                return failure("file_changed")
            return self.files.execute(operation, arguments, identity=transaction["identity"])
        if not is_edit and operation == request["name"] and transaction["phase"] == "start":
            transaction["phase"] = "done"
            return await self.apply(operation, arguments)
        return failure("invalid_worker_request")

    async def _exchange(self, process, request, operation):
        process.stdin.write(packet(request))
        await process.stdin.drain()
        transaction = {"request": request, "phase": "start"}
        committed = None
        try:
            for _ in range(3):
                call = json.loads(await process.stdout.readline())
                if type(call) is not dict:
                    return failure("invalid_worker_request")
                if set(call) == {"kind", "result"} and call["kind"] == "result":
                    result = call["result"]
                    process.stdin.close()
                    if await process.stdout.read(1) or await process.wait():
                        return failure("worker_failed")
                    if type(result) is not dict or result.get("state") not in ("succeeded", "failed"):
                        return failure("invalid_worker_result")
                    images = transaction.get("images")
                    if images is not None and result == transaction.get("public_result"):
                        result = {**result, "images": images}
                    return result
                if set(call) != {"operation", "arguments"}:
                    return failure("invalid_worker_request")
                response = await self._worker_operation(transaction, call)
                if operation == "read_image" and response["state"] == "succeeded":
                    transaction["images"] = response["value"]["images"]
                    summaries = [{key: image[key] for key in ("media_type", "size_bytes", "sha256")} for image in transaction["images"]]
                    response = {"state": "succeeded", "value": {"images": summaries}}
                    transaction["public_result"] = response
                if call["operation"] in ("create_file", "replace_file") and response["state"] == "succeeded":
                    committed = response
                process.stdin.write(packet(response))
                await process.stdin.drain()
        except asyncio.CancelledError:
            # 已发布的写入不因观察或轮次取消而撤回。
            if committed is not None:
                return committed
            raise
        return failure("invalid_worker_request")

    async def apply(self, operation, arguments):
        return self.capability(operation, arguments)

    async def _launch(self, request, operation):
        # -I 忽略环境导入配置；只装入当前安装及其可信依赖搜索路径。
        paths = [str(ROOT), str(Path(lupa.__file__).resolve().parents[1])]
        boot = "import sys; sys.path.extend(sys.argv[1:]); from dsh_lua.host.tool_worker import main; main()"
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-c", boot, *paths, env={}, cwd="/",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=LIMIT * 5,
        ))
        process = None
        try:
            process = await asyncio.shield(spawning)
            return await self._exchange(process, request, operation)
        finally:
            if process is None:
                process = await spawning
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.communicate()

    async def run(self, request, timing):
        try:
            executor = request["executor"]
            operation = TARGETS.get((executor["module"], executor["export"]))
            if not operation or operation != request["name"] or not self.capabilities().get(operation):
                return failure("permission_denied")
            arguments = request["arguments"]
            field = "file_path" if operation == "read_image" else "name"
            if type(arguments) is not dict or not basename(arguments.get(field)):
                return failure("invalid_tool_arguments")
            lock = self._locks.setdefault(arguments[field], asyncio.Lock())
            async with lock, self.slots, asyncio.timeout(10):
                with timing:
                    return await self._launch(request, operation)
        except TimeoutError:
            return failure("worker_timeout")
        except (OSError, ValueError, TypeError, KeyError):
            return failure("worker_failed")
