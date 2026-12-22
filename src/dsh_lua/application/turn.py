"""轮次驱动的 I/O、帧递送和独立观察，不裁定 Lua 业务结果。"""

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Coroutine
from uuid import uuid4

from dsh_lua.api import ApplicationError, ModelTransport, Value
from dsh_lua.application.trace import ExecutionTiming, sample_clock


type Frame = dict[str, Value]


class TurnDriver:
    def __init__(self, transport: ModelTransport | None, tools, image_budget, *, identity=None,
                 model_slots=None, internal=None, publish=None, permission_mode="read-only"):
        self.identity = dict(identity or {"session_id": uuid4().hex, "turn_id": uuid4().hex})
        self.task: asyncio.Task | None = None
        self.model_slots = model_slots or asyncio.Semaphore(8)
        self.internal = internal
        self._publish = publish
        self.permission_mode = permission_mode
        self.allow_capability = lambda operation: True
        self.acquiring = None
        self._model_lease = None
        self.accepted: asyncio.Future[Frame] = asyncio.get_running_loop().create_future()
        self.changed = asyncio.Event()
        self.signal = asyncio.Event()
        self.facts: deque[Frame] = deque()
        self.preview: Frame | None = None
        self.transport = transport
        self.tools = tools
        self.image_budget = image_budget
        self.model_timing: ExecutionTiming | None = None
        self.stream: AsyncGenerator[str | dict[str, Value], None] | None = None
        self.reading: asyncio.Task | None = None
        self.jobs: dict[asyncio.Task, tuple[str, ExecutionTiming]] = {}
        self.interruptible = set()
        self.is_interrupted = False
        self.is_observation_closed = False

    def wake(self, is_interrupt: bool) -> None:
        self.signal.set()
        if is_interrupt:
            self.is_interrupted = True
            if self.acquiring is not None:
                self.acquiring.cancel()
            if self.reading is not None:
                self.reading.cancel()
            for job in (*self.jobs, *self.interruptible):
                if not job.done() and not job.cancelling():
                    job.cancel()

    def publish(self, frame: Frame) -> None:
        if frame.get("turn_id") != self.identity["turn_id"]:
            raise ApplicationError("frame_identity_mismatch")
        if frame.get("kind") == "accepted":
            self.identity["session_id"] = frame["session_id"]
        session_id = frame.get("session_id")
        own = self.identity["session_id"]
        root = self.identity.get("root_session_id", own)
        # 任务板写在根会话，动作发生在子轮次。只放行这一条根会话帧。
        if session_id != own and not (session_id == root and frame.get("root_session_id") == root):
            raise ApplicationError("frame_identity_mismatch")
        if self._publish is not None:
            self._publish(self, frame)
        if self.is_observation_closed:
            return
        kind = frame["kind"]
        if kind == "preview":
            self.preview = frame
        else:
            if kind == "accepted":
                self.accepted.set_result(frame.copy())
            self.preview = None
            self.facts.append(frame)
        self.changed.set()

    def close_observation(self) -> None:
        self.is_observation_closed = True
        self.facts.clear()
        self.preview = None

    async def _next(self) -> Value:
        assert self.stream is not None
        if self.is_interrupted:
            raise ApplicationError("turn_interrupted")
        self.reading = asyncio.create_task(anext(self.stream))
        try:
            chunk = await self.reading
        except StopAsyncIteration:
            return None
        finally:
            self.reading = None
        if type(chunk) not in (str, dict):
            raise ValueError("模型传输必须返回正文或工具调用批次")
        if isinstance(chunk, str) and chunk:
            assert self.model_timing is not None
            self.model_timing.text()
        return chunk

    async def _open_model(self, payload):
        if self.transport is None or self.stream is not None or self.is_interrupted:
            raise ApplicationError("turn_interrupted" if self.is_interrupted else "model_transport_missing")
        assert isinstance(payload, dict)
        acquiring = asyncio.create_task(self.model_slots.acquire())
        self.acquiring = acquiring
        try:
            await acquiring
            self._model_lease = self.model_slots
            if self.is_interrupted or not self.allow_capability("model"):
                raise ApplicationError("turn_interrupted")
            self.model_timing = ExecutionTiming()
            self.model_timing.begin()
            self.stream = self.transport(payload)
        except BaseException:
            if self._model_lease is None and acquiring.done() and not acquiring.cancelled() and acquiring.exception() is None:
                self.model_slots.release()
            if self._model_lease is not None:
                self._model_lease.release()
                self._model_lease = None
            raise
        finally:
            self.acquiring = None

    def has_access(self, operation):
        if self.is_interrupted or not self.allow_capability(operation):
            return False
        if operation in ("create_file", "edit_file", "replace_file"):
            return self.permission_mode in ("workspace-write", "danger-full-access")
        return True

    def capabilities(self):
        return {name: mode for name, mode in self.tools.capabilities().items() if self.has_access(name)}

    async def _run_tool(self, request, timing):
        if request.get("executor") == {"kind": "lua"}:
            if self.internal is None:
                raise ApplicationError("host_operation_denied")
            try:
                with timing.execution():
                    return await self.internal(self, "execute_tool", request)
            finally:
                await self.internal(self, "native_settled", {"call_id": request["id"]})
        return await self.tools.run_scoped(request, timing.execution(), self.has_access)

    def _start_tool(self, request):
        if self.is_interrupted:
            raise ApplicationError("turn_interrupted")
        call_id = request["id"]
        timing = ExecutionTiming()
        job = asyncio.create_task(self._run_tool(request, timing))
        self.jobs[job] = call_id, timing

    async def _next_tool(self):
        if not self.jobs:
            raise ApplicationError("tool_batch_empty")
        done, _ = await asyncio.wait(self.jobs, return_when=asyncio.FIRST_COMPLETED)
        job = next(job for job in self.jobs if job in done)
        call_id, timing = self.jobs.pop(job)
        result = {"state": "cancelled", "code": "turn_cancelled"} if job.cancelled() else job.result()
        images = result.pop("images", None)
        if images is not None and not self.image_budget.include(images):
            result, images = {"state": "failed", "code": "image_budget_exceeded"}, None
        output = {"id": call_id, "result": result, "timing": timing.snapshot()}
        if images is not None:
            output["images"] = images
        return output

    async def _close_tools(self):
        for job in self.jobs:
            if not job.done() and not job.cancelling():
                job.cancel()
        if self.jobs:
            await asyncio.gather(*self.jobs, return_exceptions=True)
            self.jobs.clear()

    async def _close(self) -> Value:
        stream, self.stream = self.stream, None
        timing, self.model_timing = self.model_timing, None
        try:
            if stream is not None:
                await stream.aclose()
        finally:
            if timing is not None:
                timing.finish()
            if self._model_lease is not None:
                self._model_lease.release()
                self._model_lease = None
        return None if timing is None else timing.snapshot()

    async def dispatch(self, operation: str, payload: Value) -> Value:
        if operation == "clock":
            return sample_clock()
        if operation == "identity":
            return {**self.identity, "permission_mode": self.permission_mode}
        if operation == "frame":
            assert isinstance(payload, dict)
            self.publish(payload)
            return None
        if operation == "wait":
            await self.signal.wait()
            self.signal.clear()
            return None
        if operation == "model_options":
            return dict(getattr(self.transport, "request_options", {}))
        if operation == "model_open":
            await self._open_model(payload)
            return None
        if operation == "model_next":
            return await self._next()
        if operation == "model_close":
            return await self._close()
        if operation == "tool_limits":
            return {"max_parallel_tool_calls": self.tools.max_parallel_tool_calls, "max_batch_tool_calls": 64}
        if operation == "user_rules":
            from dsh_lua.host.user_agents import read_rules
            return read_rules(self.tools.files)
        if operation == "skill_catalog":
            from dsh_lua.host.user_agents import skill_catalog
            return skill_catalog(self.tools.files)
        if operation == "agent_instructions":
            from dsh_lua.host.agent_instructions import render_instructions
            return render_instructions(self.tools.files)
        if operation == "tool_capabilities":
            return self.capabilities()
        if operation == "tool_start":
            self._start_tool(payload)
            return None
        if operation == "tool_next":
            return await self._next_tool()
        if operation == "tool_close":
            await self._close_tools()
            return None
        if self.internal is not None:
            return await self.internal(self, operation, payload)
        raise ApplicationError("host_operation_denied")

    async def run(self, operation: Coroutine[None, None, Value]) -> Value:
        try:
            try:
                return await operation
            finally:
                try:
                    await self._close()
                finally:
                    await self._close_tools()
        finally:
            self.changed.set()


class TurnHandle:
    """接纳后的根轮次；关闭观察不会取消结算。"""

    def __init__(self, driver: TurnDriver, task: asyncio.Task[Value]):
        self._driver, self._task = driver, task
        self._accepted = driver.accepted.result()
        self._is_observed = False

    @property
    def session_id(self) -> str:
        return self._accepted["session_id"]

    @property
    def turn_id(self) -> str:
        return self._accepted["turn_id"]

    async def frames(self) -> AsyncGenerator[Frame, None]:
        """单消费者读取事实和最新预览；结算失败由 result 报告。"""
        if self._is_observed:
            raise ApplicationError("turn_already_observed")
        self._is_observed = True
        driver = self._driver
        try:
            while True:
                if driver.facts:
                    yield driver.facts.popleft()
                elif driver.preview is not None:
                    frame, driver.preview = driver.preview, None
                    yield frame
                elif self._task.done():
                    return
                else:
                    driver.changed.clear()
                    await driver.changed.wait()
        finally:
            driver.close_observation()

    async def result(self) -> Frame:
        """等待 Lua 终态；取消等待不影响轮次。"""
        result = await asyncio.shield(self._task)
        assert isinstance(result, dict)
        from copy import deepcopy
        return deepcopy(result)
