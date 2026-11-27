"""应用拥有在途驱动；关闭先停接纳，再排空和卸载。"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar

from dsh_lua.api import MAX_CONTEXT, ApplicationError, ApplicationSpec, RunInput, Value
from dsh_lua.application.turn import TurnDriver, TurnHandle
from dsh_lua.application.trace import sample_clock
from dsh_lua.bootstrap import EmbeddedRuntime, check_text
from dsh_lua.host.image_input import ImageBudget, validate_images
from dsh_lua.host.tool_process import ToolProcesses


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
        task = asyncio.create_task(self._drive(runtime.invoke(operation, encoded)))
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
        payload = {"prompt": request.prompt, "session_id": request.session_id}
        images = validate_images(request.images)
        if images:
            payload["images"] = [image.payload() for image in images]
        if self._max_context is not None:
            payload["max_context"] = self._max_context
        if self._max_steps is not None:
            payload["max_steps"] = self._max_steps
        encoded = runtime.encode(payload)
        driver = TurnDriver(self._transport, self._tools, ImageBudget(images))
        turn_id = driver.identity["turn_id"]
        self._turns[turn_id] = driver
        task = self._track(driver.run(runtime.invoke("start_turn", encoded, driver.dispatch)))

        def release(completed):
            self._turns.pop(turn_id, None)
            driver.changed.set()
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(release)
        await asyncio.wait((task, driver.accepted), return_when=asyncio.FIRST_COMPLETED)
        if not driver.accepted.done():
            task.result()
            raise ApplicationError("turn_admission_missing")
        return TurnHandle(driver, task)

    async def _control_host(self, operation: str, payload: Value) -> Value:
        if operation == "clock":
            return sample_clock()
        if operation == "control":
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
            if self._is_turn_backend:
                await runtime.invoke("close_turns", runtime.encode(None), self._control_host)
            if self._invocations:
                await asyncio.wait(self._invocations)
            await runtime.close()
        finally:
            try:
                await self._tools.aclose()
            finally:
                self._runtime = None

    async def aclose(self) -> None:
        """停止接纳并等待在途调用；重复关闭观察同一个释放结果。"""
        self._check_access()
        if self._closing is None:
            self._closing = asyncio.create_task(self._drive(self._close()))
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
    runtime = EmbeddedRuntime(spec)
    tools = ToolProcesses(spec.workspace, spec.permission_mode,
                          max_parallel_tool_calls=parallel, tool_modules=spec.tool_modules)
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
