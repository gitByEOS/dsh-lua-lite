"""轮次驱动的 I/O、帧递送和独立观察，不裁定 Lua 业务结果。"""

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Coroutine
from uuid import uuid4

from dsh_lua.api import ApplicationError, ModelTransport, Value
from dsh_lua.application.trace import ExecutionTiming, sample_clock


type Frame = dict[str, Value]


class TurnDriver:
    def __init__(self, transport: ModelTransport | None, tools, image_budget):
        self.identity = {"session_id": uuid4().hex, "turn_id": uuid4().hex}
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
        self.is_interrupted = False
        self.is_observation_closed = False

    def wake(self, is_interrupt: bool) -> None:
        self.signal.set()
        if is_interrupt:
            self.is_interrupted = True
            if self.reading is not None:
                self.reading.cancel()
            for job in self.jobs:
                if not job.done() and not job.cancelling():
                    job.cancel()

    def publish(self, frame: Frame) -> None:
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

    def _open_model(self, payload):
        if self.transport is None or self.stream is not None or self.is_interrupted:
            raise ApplicationError("模型传输不可用")
        assert isinstance(payload, dict)
        self.model_timing = ExecutionTiming()
        self.model_timing.begin()
        self.stream = self.transport(payload)

    def _start_tool(self, request):
        if self.is_interrupted:
            raise ApplicationError("turn_interrupted")
        call_id = request["id"]
        timing = ExecutionTiming()
        job = asyncio.create_task(self.tools.run(request, timing.execution()))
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
        if stream is not None:
            try:
                await stream.aclose()
            finally:
                assert timing is not None
                timing.finish()
        return None if timing is None else timing.snapshot()

    async def dispatch(self, operation: str, payload: Value) -> Value:
        if operation == "clock":
            return sample_clock()
        if operation == "identity":
            return dict(self.identity)
        if operation == "frame":
            assert isinstance(payload, dict)
            self.publish(payload)
            return None
        if operation == "wait":
            await self.signal.wait()
            self.signal.clear()
            return None
        if operation == "model_open":
            self._open_model(payload)
            return None
        if operation == "model_next":
            return await self._next()
        if operation == "model_close":
            return await self._close()
        if operation == "tool_limits":
            return {"max_parallel_tool_calls": self.tools.max_parallel_tool_calls, "max_batch_tool_calls": 64}
        if operation == "tool_capabilities":
            return self.tools.capabilities()
        if operation == "tool_start":
            self._start_tool(payload)
            return None
        if operation == "tool_next":
            return await self._next_tool()
        if operation == "tool_close":
            await self._close_tools()
            return None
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
