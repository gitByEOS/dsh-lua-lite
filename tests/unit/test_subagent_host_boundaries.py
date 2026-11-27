"""模型许可与worker能力边界不承载Lua委派业务。"""

import asyncio
from contextlib import nullcontext
from functools import wraps

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, open_application
from dsh_lua.application.turn import TurnDriver
from dsh_lua.host.image_input import ImageBudget
from dsh_lua.host.tool_process import ToolProcesses


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 8))
    return run


def driver(transport, slots):
    return TurnDriver(transport, None, ImageBudget(()), model_slots=slots)


class SignalledSlots:
    def __init__(self):
        self.slots = asyncio.Semaphore(1)
        self.waiting = asyncio.Event()
        self.acquired = asyncio.Event()
        self.acquires = 0
        self.releases = 0

    async def acquire(self):
        self.waiting.set()
        await self.slots.acquire()
        self.acquires += 1
        self.acquired.set()
        return True

    def release(self):
        self.releases += 1
        self.slots.release()


@bounded
async def test_task010_model_slot_wait_is_cancellable_without_transport():
    slots = SignalledSlots()
    await slots.slots.acquire()
    requests = []

    def transport(request):
        requests.append(request)
        raise AssertionError("取消排队不能发起模型请求")

    current = driver(transport, slots)
    opening = asyncio.create_task(current.dispatch("model_open", {}))
    await slots.waiting.wait()
    current.wake(True)
    try:
        await opening
    except (asyncio.CancelledError, ApplicationError):
        pass
    else:
        raise AssertionError("排队等待应被中断")
    await current.dispatch("model_close", None)
    assert not requests and slots.acquires == slots.releases == 0
    slots.slots.release()
    await asyncio.wait_for(slots.slots.acquire(), 1)
    assert slots.slots.locked()
    slots.slots.release()


@bounded
async def test_task010_cancel_after_model_acquire_never_opens_transport():
    slots = SignalledSlots()
    requests = []

    def transport(request):
        requests.append(request)
        raise AssertionError("获槽后必须重验中断")

    current = driver(transport, slots)
    opening = asyncio.create_task(current.dispatch("model_open", {}))
    await slots.acquired.wait()
    current.wake(True)
    with pytest.raises(ApplicationError) as issue:
        await opening
    assert issue.value.code == "turn_interrupted"
    await current.dispatch("model_close", None)
    await current.dispatch("model_close", None)
    assert not requests and slots.acquires == slots.releases == 1
    await asyncio.wait_for(slots.slots.acquire(), 1)
    assert slots.slots.locked()
    slots.slots.release()


@bounded
async def test_task010_transport_initialization_failure_returns_model_lease_once():
    slots = SignalledSlots()

    def broken(_):
        raise RuntimeError("初始化失败")

    current = driver(broken, slots)
    with pytest.raises(RuntimeError):
        await current.dispatch("model_open", {})
    await current.dispatch("model_close", None)
    await current.dispatch("model_close", None)
    assert slots.acquires == slots.releases == 1
    await asyncio.wait_for(slots.slots.acquire(), 1)
    assert slots.slots.locked()
    slots.slots.release()


@bounded
async def test_task010_stream_failure_and_repeated_close_return_model_lease_once():
    slots = SignalledSlots()

    async def broken(_):
        yield "首段"
        raise RuntimeError("流异常")

    current = driver(broken, slots)
    await current.dispatch("model_open", {})
    assert await current.dispatch("model_next", None) == "首段"
    with pytest.raises(RuntimeError):
        await current.dispatch("model_next", None)
    await current.dispatch("model_close", None)
    await current.dispatch("model_close", None)
    assert slots.acquires == slots.releases == 1
    await asyncio.wait_for(slots.slots.acquire(), 1)
    assert slots.slots.locked()
    slots.slots.release()


def write_request(name, text):
    return {"id": name, "name": "create_file", "arguments": {"name": name, "text": text},
            "executor": {"module": "tools.workspace", "export": "create"}}


@bounded
async def test_task010_worker_capability_scope_does_not_leak_between_calls(tmp_path, monkeypatch):
    executor = ToolProcesses(tmp_path, "workspace-write", max_parallel_tool_calls=2)
    parent_entered, release_parent = asyncio.Event(), asyncio.Event()
    operation = ToolProcesses._worker_operation
    pids = []
    exchange = ToolProcesses._exchange

    async def gate(self, transaction, call):
        if call["arguments"].get("name") == "parent.txt":
            parent_entered.set()
            await release_parent.wait()
        return await operation(self, transaction, call)

    async def track(self, process, request, kind):
        pids.append(process.pid)
        return await exchange(self, process, request, kind)

    monkeypatch.setattr(ToolProcesses, "_worker_operation", gate)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    try:
        parent = asyncio.create_task(executor.run_scoped(write_request("parent.txt", "父可写"), nullcontext(), lambda _: True))
        await parent_entered.wait()
        child = await executor.run_scoped(write_request("child.txt", "子不得写"), nullcontext(), lambda _: False)
        assert child == {"state": "failed", "code": "permission_denied"}
        assert not (tmp_path / "child.txt").exists()
        release_parent.set()
        assert (await parent)["state"] == "succeeded"
        assert (tmp_path / "parent.txt").read_text() == "父可写"
        after = await executor.run_scoped(write_request("after.txt", "作用域恢复"), nullcontext(), lambda _: True)
        assert after["state"] == "succeeded"
        assert (tmp_path / "after.txt").read_text() == "作用域恢复"
        assert len(set(pids)) == 1
    finally:
        release_parent.set()
        await executor.aclose()


@bounded
async def test_task010_worker_rechecks_revoked_scope_at_capability_boundary(tmp_path, monkeypatch):
    executor = ToolProcesses(tmp_path, "workspace-write", max_parallel_tool_calls=1)
    reached, release = asyncio.Event(), asyncio.Event()
    state = {"is_allowed": True}
    operation = ToolProcesses._worker_operation

    async def gate(self, transaction, call):
        reached.set()
        await release.wait()
        return await operation(self, transaction, call)

    monkeypatch.setattr(ToolProcesses, "_worker_operation", gate)
    try:
        task = asyncio.create_task(executor.run_scoped(write_request("revoked.txt", "不得落盘"), nullcontext(),
                                                       lambda _: state["is_allowed"]))
        await reached.wait()
        state["is_allowed"] = False
        release.set()
        assert await task == {"state": "failed", "code": "permission_denied"}
        assert not (tmp_path / "revoked.txt").exists()
    finally:
        release.set()
        await executor.aclose()


@bounded
async def test_task010_cancel_capability_wait_preserves_other_worker_and_lease(tmp_path, monkeypatch):
    for name in ("holder", "queued", "after"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    executor = ToolProcesses(tmp_path, "read-only", max_parallel_tool_calls=2)
    executor.capability_slots = asyncio.Semaphore(1)
    entered, queued, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    operation = ToolProcesses._worker_operation
    apply = ToolProcesses.apply
    applied = []

    def request(name):
        return {"id": name, "name": "preview_text", "arguments": {"name": name},
                "executor": {"module": "tools.workspace", "export": "preview"}}

    async def gate(self, transaction, call):
        if call["arguments"].get("name") == "queued":
            queued.set()
        return await operation(self, transaction, call)

    async def hold(self, kind, arguments):
        applied.append(arguments["name"])
        if arguments["name"] == "holder":
            entered.set()
            await release.wait()
        return await apply(self, kind, arguments)

    monkeypatch.setattr(ToolProcesses, "_worker_operation", gate)
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    try:
        holder = asyncio.create_task(executor.run_scoped(request("holder"), nullcontext(), lambda _: True))
        await entered.wait()
        child = asyncio.create_task(executor.run_scoped(request("queued"), nullcontext(), lambda _: True))
        await queued.wait()
        child.cancel()
        with pytest.raises(asyncio.CancelledError):
            await child
        assert not holder.done() and applied == ["holder"]
        release.set()
        assert (await holder)["state"] == "succeeded"
        assert (await executor.run_scoped(request("after"), nullcontext(), lambda _: True))["state"] == "succeeded"
        assert applied == ["holder", "after"]
        await asyncio.wait_for(executor.capability_slots.acquire(), 1)
        assert executor.capability_slots.locked()
        executor.capability_slots.release()
    finally:
        release.set()
        await executor.aclose()


@pytest.mark.parametrize("field", ("max_parallel_model_calls", "max_parallel_capability_calls"))
@pytest.mark.parametrize("value", (0, -1, True, 1.5, "1", 2**63))
def test_task010_supply_limits_reject_invalid_signed64_positive_integers(field, value):
    async def run():
        with pytest.raises(ApplicationError) as issue:
            async with open_application(ApplicationSpec(**{field: value})):
                raise AssertionError("非法许可配置不得打开应用")
        assert issue.value.code == "invalid_" + field

    asyncio.run(asyncio.wait_for(run(), 5))
