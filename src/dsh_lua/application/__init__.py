"""应用拥有在途驱动；关闭先停接纳，再排空和卸载。"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

from dsh_lua.api import MAX_CONTEXT, ApplicationError, ApplicationSpec, RunInput, Value
from dsh_lua.application.turn import TurnDriver, TurnHandle
from dsh_lua.application.tree import TreeTasks
from dsh_lua.application.trace import sample_clock
from dsh_lua.bootstrap import EmbeddedRuntime, check_text
from dsh_lua.host.image_input import ImageBudget, validate_images
from dsh_lua.host.tool_process import ToolProcesses
from dsh_lua.host.project_store import ProjectStore


_drivers: ContextVar[tuple[Application, ...]] = ContextVar("dsh_lua_drivers", default=())


async def _settle[T](task: asyncio.Task[T]) -> T:
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancellation = error
        except Exception:
            break
    try:
        result = task.result()
    except Exception as error:
        if cancellation:
            raise BaseExceptionGroup("等待者取消且应用操作失败", [cancellation, error]) from None
        raise
    if cancellation:
        raise cancellation
    return result


class Application:
    """由 open_application 交付，同一实例只在其打开的事件循环使用。"""

    def __init__(self, runtime: EmbeddedRuntime, spec: ApplicationSpec, tools: ToolProcesses):
        self._runtime: EmbeddedRuntime | None = runtime
        self._loop = asyncio.get_running_loop()
        self._invocations: set[asyncio.Task[Value]] = set()
        self._turns: dict[str, TurnDriver] = {}
        self._transport = spec.model_transport
        self._max_context = spec.max_context
        self._max_steps = spec.max_steps
        self._tools = tools
        self._store = ProjectStore(spec.project_home, spec.workspace)
        self._storage_failure = None
        self._storage_generation = 0
        self._storage_changed = asyncio.Event()
        self._permission_mode = spec.permission_mode
        self._model_slots = asyncio.Semaphore(spec.max_parallel_model_calls)
        self._trees = TreeTasks()
        self._agents = {}
        self._children = {}
        self._native_calls = {}
        self._stopped_agents = set()
        self._is_turn_backend = False
        self._closing: asyncio.Task[None] | None = None

    def _check_access(self):
        if asyncio.get_running_loop() is not self._loop:
            raise ApplicationError("application_wrong_loop")
        if self in _drivers.get():
            raise ApplicationError("application_reentrant")

    async def _drive[T](self, operation: Coroutine[None, None, T]) -> T:
        token = _drivers.set((*_drivers.get(), self))
        try:
            return await operation
        finally:
            _drivers.reset(token)

    async def invoke(self, operation: str, payload: Value) -> Value:
        """调用已装配的 Lua 应用服务；取消等待不会遗弃 Lua 协程。"""
        self._check_access()
        if self._closing is not None:
            raise ApplicationError("application_closed")
        if type(operation) is not str or not operation:
            raise ApplicationError("invalid_application_operation")
        try:
            check_text(operation)
        except UnicodeError as error:
            raise ApplicationError("invalid_application_operation") from error
        runtime = self._runtime
        assert runtime is not None
        encoded = runtime.encode(payload)
        task = asyncio.create_task(self._drive(runtime.invoke(operation, encoded, self._control_host)))
        self._invocations.add(task)
        try:
            return await _settle(task)
        finally:
            self._invocations.remove(task)

    def _check_turn_backend(self) -> EmbeddedRuntime:
        self._check_access()
        if self._closing is not None:
            raise ApplicationError("application_closed")
        if not self._is_turn_backend:
            raise ApplicationError("turn_backend_missing")
        if self._storage_failure is not None:
            raise self._storage_failure
        assert self._runtime is not None
        return self._runtime

    def _track(self, operation: Coroutine[None, None, Value]) -> asyncio.Task[Value]:
        task = asyncio.create_task(self._drive(operation))
        self._invocations.add(task)
        task.add_done_callback(self._invocations.discard)
        return task

    async def start_turn(self, request: RunInput) -> TurnHandle:
        """仅等待 Lua 接纳；接纳后的运行由应用持有。"""
        runtime = self._check_turn_backend()
        if type(request) is not RunInput:
            raise ApplicationError("invalid_turn_input")
        known = self._agents.get(request.session_id) if type(request.session_id) is str else None
        if known is not None and known["identity"].get("depth", 0) > 0:
            raise ApplicationError("subagent_not_resumable")
        payload = {"prompt": request.prompt, "session_id": request.session_id}
        images = validate_images(request.images)
        if images:
            payload["images"] = [image.payload() for image in images]
        if self._max_context is not None:
            payload["max_context"] = self._max_context
        if self._max_steps is not None:
            payload["max_steps"] = self._max_steps
        session_id = request.session_id or uuid4().hex
        identity = {"session_id": session_id, "turn_id": uuid4().hex,
                    "root_session_id": session_id, "depth": 0}
        identity["root_turn_id"] = identity["turn_id"]
        driver, task = self._launch("start_turn", payload, identity, ImageBudget(images), self._permission_mode)
        await asyncio.wait((task, driver.accepted), return_when=asyncio.FIRST_COMPLETED)
        if not driver.accepted.done():
            task.result()
            raise ApplicationError("turn_admission_missing")
        return TurnHandle(driver, task)

    def _publish(self, driver, frame):
        root = driver.identity["root_session_id"]
        if frame["kind"] == "accepted":
            self._agents[frame["session_id"]] = {"identity": dict(driver.identity), "permission_mode": driver.permission_mode}
        self._trees.publish(root, frame)

    def _launch(self, operation, payload, identity, images, permission_mode):
        runtime = self._runtime
        assert runtime is not None
        driver = TurnDriver(self._transport, self._tools, images, identity=identity,
                            model_slots=self._model_slots, internal=self._driver_host,
                            publish=self._publish, permission_mode=permission_mode)
        turn_id = identity["turn_id"]
        driver.allow_capability = lambda operation: identity["session_id"] not in self._stopped_agents
        self._turns[turn_id] = driver
        async def run():
            try:
                result = await driver.run(runtime.invoke(operation, runtime.encode(payload), driver.dispatch))
            except ApplicationError as error:
                if identity.get("run_id") is not None:
                    failed = {"state": "failed", "code": error.code, "session_id": identity["session_id"],
                              "turn_id": identity["turn_id"]}
                    await runtime.invoke("complete_child", runtime.encode({"run_id": identity["run_id"], "result": failed}), driver.dispatch)
                raise
            if identity.get("run_id") is not None:
                await runtime.invoke("complete_child", runtime.encode({"run_id": identity["run_id"], "result": result}), driver.dispatch)
            return result

        task = self._track(run())
        self._trees.track(task, identity["root_session_id"])

        def release(completed):
            self._turns.pop(turn_id, None)
            driver.changed.set()
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(release)
        return driver, task

    def _turn_options(self, prompt, session_id=None):
        payload = {"prompt": prompt, "session_id": session_id}
        if self._max_context is not None:
            payload["max_context"] = self._max_context
        if self._max_steps is not None:
            payload["max_steps"] = self._max_steps
        return payload

    async def _driver_host(self, driver, operation, payload):
        runtime = self._runtime
        assert runtime is not None
        if operation == "execute_tool":
            task = asyncio.current_task()
            source = driver.identity["session_id"], driver.identity["turn_id"], payload["id"]
            self._native_calls[task] = source
            try:
                return await runtime.invoke("execute_tool", runtime.encode(payload), driver.dispatch)
            finally:
                self._native_calls.pop(task, None)
        if operation == "native_settled":
            key = driver.identity["turn_id"], payload["call_id"]
            entry = self._children.get(key)
            if entry is not None:
                entry["settled"].set()
            return None
        if operation == "child_identity":
            if driver.is_interrupted or self._closing is not None:
                return {"state": "cancelled", "code": "turn_cancelled"}
            call_id = payload["call_id"]
            key = driver.identity["turn_id"], call_id
            if key not in self._children:
                identity = {"session_id": uuid4().hex, "turn_id": uuid4().hex, "run_id": uuid4().hex,
                            "root_session_id": driver.identity["root_session_id"],
                            "root_turn_id": driver.identity["root_turn_id"],
                            "parent_session_id": driver.identity["session_id"],
                            "parent_turn_id": driver.identity["turn_id"], "parent_call_id": call_id,
                            "depth": driver.identity.get("depth", 0) + 1}
                self._children[key] = {"identity": identity, "owner": driver, "state": "reserved",
                                       "settled": asyncio.Event()}
            return dict(self._children[key]["identity"])
        if operation == "child_start":
            identity = payload["identity"]
            key = driver.identity["turn_id"], identity.get("parent_call_id")
            reserved = self._children.get(key)
            if reserved is None or reserved["owner"] is not driver or reserved["identity"] != identity or reserved["state"] != "reserved":
                return {"state": "rejected", "code": "invalid_child_identity"}
            if driver.is_interrupted or self._closing is not None:
                reserved["state"] = "cancelled"
                return {"state": "cancelled", "code": "turn_cancelled"}
            mode = payload.get("permission_mode") or driver.permission_mode
            if mode not in ("read-only", "workspace-write") or (mode == "workspace-write" and driver.permission_mode != mode):
                return {"state": "rejected", "code": "permission_denied"}
            reserved["state"] = "started"
            _, task = self._launch("start_turn", self._turn_options(payload["prompt"]), identity, ImageBudget(()), mode)
            reserved["task"] = task
            return {"state": "accepted"}
        if operation == "agent_wake":
            if self._closing is not None:
                return {"state": "cancelled", "code": "application_closed"}
            session_id = payload["session_id"]
            agent = self._agents.get(session_id)
            if agent is None or agent["identity"]["root_session_id"] != driver.identity["root_session_id"]:
                return {"state": "rejected", "code": "agent_not_found"}
            identity = {**agent["identity"], "turn_id": uuid4().hex}
            self._launch("continue_agent", self._turn_options("", session_id), identity, ImageBudget(()), agent["permission_mode"])
            return {"state": "accepted"}
        return await self._control_host(operation, payload)

    async def _storage_write(self, operation, *arguments):
        if self._storage_failure is not None:
            raise self._storage_failure
        try:
            result = await operation(*arguments)
        except ApplicationError as error:
            if error.code.startswith("storage"):
                self._storage_failure = error
            raise
        self._storage_generation += 1
        self._storage_changed.set()
        return result

    async def _control_host(self, operation: str, payload: Value) -> Value:
        if operation == "storage_info":
            return await self._store.info()
        if operation == "storage_service":
            return await self._store.service(payload["operation"], payload["payload"])
        if operation == "storage_handle":
            name = payload["operation"]
            if name in ("append", "flush"):
                return await self._storage_write(self._store.handle, name, payload["payload"])
            return await self._store.handle(name, payload["payload"])
        if operation == "storage_append_batch":
            return await self._storage_write(self._store.append_batch, payload["events"])
        if operation == "storage_frame":
            self._trees.publish(payload["root_session_id"], payload)
            return None
        if operation == "storage_generation":
            return self._storage_generation
        if operation == "storage_wait":
            if self._closing is not None:
                raise ApplicationError("application_closed")
            while self._storage_generation == payload["generation"]:
                if self._closing is not None:
                    raise ApplicationError("application_closed")
                self._storage_changed.clear()
                if self._storage_generation == payload["generation"]:
                    await self._storage_changed.wait()
            return self._storage_generation
        if operation == "storage_flush":
            if self._storage_failure is not None:
                raise self._storage_failure
            try:
                return await self._store.flush()
            except ApplicationError as error:
                self._storage_failure = error
                raise
        if operation == "storage_load_tree":
            try:
                tree = await self._store.load_tree(payload["root_session_id"])
            except ApplicationError as error:
                if error.code == "invalid_request":
                    raise ApplicationError("session_not_found") from error
                raise
            for header in tree["headers"]:
                identity = {key: header[key] for key in (
                    "session_id", "root_session_id", "depth", "parent_session_id",
                    "parent_turn_id", "parent_call_id", "run_id") if header.get(key) is not None}
                identity["root_turn_id"] = uuid4().hex
                self._agents[header["session_id"]] = {"identity": identity,
                    "permission_mode": header["permission_mode"]}
            return tree
        if operation == "storage_query":
            return await self._store.query(payload["operation"], payload["payload"])
        if operation == "clock":
            return sample_clock()
        if operation == "control":
            return None
        if operation in ("tree_wait", "tree_observe", "tree_state") and isinstance(payload, dict):
            session_id = payload["session_id"]
            agent = self._agents.get(session_id)
            if agent is None:
                raise ApplicationError("session_not_found")
            root = agent["identity"]["root_session_id"]
            if operation == "tree_wait":
                return await self._trees.wait(root)
            if operation == "tree_observe":
                return await self._trees.observe(root, payload.get("after_event_id", 0))
            return {"is_settled": self._trees.is_settled(root)}
        if operation == "child_wait" and isinstance(payload, dict):
            source = payload["parent_session_id"], payload["parent_turn_id"]
            selected_calls = set(payload["call_ids"])
            creating = [task for task, owner in self._native_calls.items()
                        if owner[:2] == source and owner[2] in selected_calls]
            if creating:
                await asyncio.wait(creating)
            entries = [entry for entry in self._children.values()
                       if entry["identity"]["parent_session_id"] == payload["parent_session_id"]
                       and entry["identity"]["parent_turn_id"] == payload["parent_turn_id"]
                       and entry["identity"]["parent_call_id"] in selected_calls]
            if entries:
                await asyncio.gather(*(entry["settled"].wait() for entry in entries))
                jobs = [entry["task"] for entry in entries if "task" in entry]
                if jobs:
                    await asyncio.wait(jobs)
            return None
        if operation == "stop_driver" and isinstance(payload, dict):
            self._stopped_agents.add(payload["session_id"])
            for driver in tuple(self._turns.values()):
                if driver.identity["session_id"] == payload["session_id"]:
                    driver.wake(True)
            return None
        if operation in ("signal", "frame") and isinstance(payload, dict):
            driver = self._turns.get(payload["turn_id"])
            if driver is not None:
                if operation == "frame":
                    driver.publish(payload)
                else:
                    driver.wake(payload["is_interrupt"] is True)
            return None
        raise ApplicationError("host_operation_denied")

    async def _control(self, operation: str, payload: Value) -> Value:
        runtime = self._check_turn_backend()
        encoded = runtime.encode(payload)
        return await _settle(self._track(runtime.invoke(operation, encoded, self._control_host)))

    async def cancel_turn(self, session_id: str, turn_id: str) -> bool:
        """请求取消当前实例中匹配的轮次。"""
        return (await self._control("cancel_turn", {"session_id": session_id, "turn_id": turn_id})) is True

    async def get_approval(self, request_id: str) -> Value:
        """查询与观察者无关的在途审批。"""
        return await self._control("get_approval", {"request_id": request_id})

    async def respond_approval(self, request_id: str, decision: str) -> bool:
        """答复一次未决审批；过期或未知请求返回 False。"""
        return (await self._control("respond_approval", {"request_id": request_id, "decision": decision})) is True

    async def _close(self):
        runtime = self._runtime
        assert runtime is not None
        try:
            if self._is_turn_backend and self._storage_failure is None:
                await runtime.invoke("close_turns", runtime.encode(None), self._control_host)
            if self._storage_failure is not None:
                for driver in tuple(self._turns.values()):
                    driver.wake(True)
            while self._invocations:
                await asyncio.wait(tuple(self._invocations))
            try:
                await runtime.close(self._control_host)
            except ApplicationError:
                if self._storage_failure is not None:
                    raise self._storage_failure from None
                raise
        finally:
            try:
                await self._tools.aclose()
            finally:
                try:
                    await self._store.close()
                finally:
                    self._runtime = None

    async def aclose(self) -> None:
        """停止接纳并等待在途调用；重复关闭观察同一个释放结果。"""
        self._check_access()
        if self._closing is None:
            self._closing = asyncio.create_task(self._drive(self._close()))
            self._storage_changed.set()
        await _settle(self._closing)

    async def _open(self, spec: ApplicationSpec) -> None:
        runtime = self._runtime
        assert runtime is not None

        async def open_runtime():
            self._is_turn_backend = await runtime.open(spec) is True

        await _settle(asyncio.create_task(self._drive(open_runtime())))


@asynccontextmanager
async def open_application(spec: ApplicationSpec):
    """装配可信 Lua 目录；失败或取消时，先结算启动再释放已注册资源。"""
    limit = spec.max_context
    if limit is not None and (type(limit) is not int or not 0 < limit <= MAX_CONTEXT):
        raise ApplicationError("invalid_max_context")
    steps = spec.max_steps
    if steps is not None and (type(steps) is not int or steps <= 0):
        raise ApplicationError("invalid_max_steps")
    parallel = spec.max_parallel_tool_calls
    if type(parallel) is not int or not 1 <= parallel <= MAX_CONTEXT:
        raise ApplicationError("invalid_max_parallel_tool_calls")
    if not isinstance(spec.tool_modules, Mapping):
        raise ApplicationError("invalid_tool_modules")
    for value, code in ((spec.max_parallel_model_calls, "invalid_max_parallel_model_calls"),
                        (spec.max_parallel_capability_calls, "invalid_max_parallel_capability_calls")):
        if value is not None and (type(value) is not int or not 1 <= value <= MAX_CONTEXT):
            raise ApplicationError(code)
    if spec.max_parallel_model_calls is None:
        raise ApplicationError("invalid_max_parallel_model_calls")
    runtime = EmbeddedRuntime(spec)
    workspace = None
    if spec.workspace is not None:
        try:
            workspace = Path(spec.workspace).expanduser().resolve(strict=True)
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            raise ApplicationError("invalid_workspace") from error
    tools = ToolProcesses(workspace, spec.permission_mode,
                          max_parallel_tool_calls=parallel, tool_modules=spec.tool_modules)
    if spec.max_parallel_capability_calls is not None:
        tools.capability_slots = asyncio.Semaphore(spec.max_parallel_capability_calls)
    app = Application(runtime, spec, tools)
    try:
        await app._open(spec)
        yield app
    except BaseException as error:
        try:
            await app.aclose()
        except BaseException as cleanup:
            if cleanup is error:
                raise
            raise BaseExceptionGroup("应用运行与关闭均未成功", [error, cleanup]) from None
        raise
    else:
        await app.aclose()
