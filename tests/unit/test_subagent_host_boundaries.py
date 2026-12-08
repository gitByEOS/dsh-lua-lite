"""模型许可与worker能力边界不承载Lua委派业务。"""

import asyncio
from contextlib import nullcontext
from functools import wraps
from types import SimpleNamespace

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


def host_application(tmp_path):
    from dsh_lua.application import Application

    app = Application(object(), ApplicationSpec(project_home=tmp_path, permission_mode="workspace-write", approval_policy="ask"), None)
    parent = SimpleNamespace(identity={"session_id": "parent", "turn_id": "sender-turn",
        "root_session_id": "parent", "root_turn_id": "root-turn", "depth": 0},
        permission_mode="workspace-write", is_interrupted=False)
    child = {"session_id": "child", "turn_id": "old-turn", "run_id": "old-run",
        "root_session_id": "parent", "root_turn_id": "old-root-turn", "depth": 1,
        "parent_session_id": "parent", "parent_turn_id": "creation-turn", "parent_call_id": "creation-call"}
    app._agents["parent"] = {"identity": dict(parent.identity), "permission_mode": "workspace-write"}
    app._agents["child"] = {"identity": child, "permission_mode": "read-only"}
    return app, parent, child


@bounded
async def test_task015_target_signal_observes_release_without_storage_write(tmp_path):
    app, _, _ = host_application(tmp_path)
    payload = {"session_id": "child"}
    generation = await app._control_host("agent_generation", payload)
    waiting = asyncio.create_task(app._control_host("agent_wait", {**payload, "generation": generation}))
    await asyncio.sleep(0)
    assert not waiting.done()
    assert await app._control_host("agent_notify", payload) == generation + 1
    assert await asyncio.wait_for(waiting, 1) == generation + 1
    assert await app._control_host("agent_wait", {**payload, "generation": generation}) == generation + 1


@bounded
async def test_task015_control_reservation_survives_sender_turn_record_replacement(tmp_path, monkeypatch):
    app, _, _ = host_application(tmp_path)
    identity = await app._control_host("child_identity", {
        "parent_session_id": "parent", "session_id": "child", "call_id": "follow-control"})
    previous = app._agents["parent"]
    app._agents["parent"] = {**previous, "identity": {**previous["identity"], "turn_id": "later-turn"}}
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    assert await app._control_host("child_start", {"identity": identity, "is_continuation": True,
        "permission_mode": "read-only"}) == {"state": "accepted"}
    assert len(calls) == 1 and calls[0][2] == identity


@bounded
async def test_task015_existing_child_identity_reuses_session_with_fresh_activation(tmp_path):
    app, parent, child = host_application(tmp_path)
    original = dict(child)
    payload = {"call_id": "follow-up", "session_id": "child", "root_session_id": "forged",
        "parent_session_id": "forged", "depth": 0}
    identity = await app._driver_host(parent, "child_identity", payload)
    assert identity["session_id"] == "child"
    assert identity["root_session_id"] == "parent" and identity["depth"] == 1
    assert identity["parent_session_id"] == "parent"
    assert identity["parent_turn_id"] == "sender-turn" and identity["parent_call_id"] == "follow-up"
    assert identity["turn_id"] != child["turn_id"] and identity["run_id"] != child["run_id"]
    assert await app._driver_host(parent, "child_identity", payload) == identity
    assert app._agents["child"]["identity"] == original


@pytest.mark.parametrize("target", ("unknown", "parent", "foreign", "reparented", ""))
@bounded
async def test_task015_existing_child_identity_rejects_unregistered_or_wrong_tree(tmp_path, target):
    app, parent, child = host_application(tmp_path)
    app._agents["foreign"] = {"identity": {**child, "root_session_id": "elsewhere"}, "permission_mode": "read-only"}
    app._agents["reparented"] = {"identity": {**child, "parent_session_id": "elsewhere"}, "permission_mode": "read-only"}
    result = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": target})
    assert result == {"state": "rejected", "code": "invalid_child_identity"}
    assert not app._children


@bounded
async def test_task015_reserved_identity_cannot_switch_target(tmp_path):
    app, parent, _ = host_application(tmp_path)
    identity = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": "child"})
    result = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": "parent"})
    assert result == {"state": "rejected", "code": "invalid_child_identity"}
    assert app._children[("sender-turn", "follow-up")]["identity"] == identity


@bounded
async def test_task015_continuation_starts_existing_session_without_original_prompt(tmp_path, monkeypatch):
    app, parent, _ = host_application(tmp_path)
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": "child"})
    result = await app._driver_host(parent, "child_start", {"identity": identity,
        "is_continuation": True, "prompt": "不得重新输入", "permission_mode": "read-only"})
    assert result == {"state": "accepted"}
    assert calls[0][0] == "continue_agent"
    assert calls[0][1] == {"prompt": "", "session_id": "child"}
    assert calls[0][2] == identity and calls[0][4] == "read-only"


@pytest.mark.parametrize("parent_mode,child_mode", (("workspace-write", "read-only"), ("read-only", "workspace-write")))
@bounded
async def test_task015_continuation_preserves_original_child_permission(tmp_path, monkeypatch, parent_mode, child_mode):
    app, parent, _ = host_application(tmp_path)
    parent.permission_mode = parent_mode
    app._agents["child"]["permission_mode"] = child_mode
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": "child"})
    result = await app._driver_host(parent, "child_start", {"identity": identity,
        "is_continuation": True, "permission_mode": "workspace-write"})
    if child_mode == "read-only":
        assert result == {"state": "rejected", "code": "permission_denied"}
        assert calls == []
    else:
        assert result == {"state": "accepted"}
        assert len(calls) == 1 and calls[0][4] == "workspace-write"


@pytest.mark.parametrize("is_continuation", (False, None, "true"))
@bounded
async def test_task015_existing_child_requires_explicit_continuation(tmp_path, monkeypatch, is_continuation):
    app, parent, _ = host_application(tmp_path)
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "follow-up", "session_id": "child"})
    result = await app._driver_host(parent, "child_start", {"identity": identity,
        "is_continuation": is_continuation, "prompt": "不能走根入口", "permission_mode": "read-only"})
    assert result == {"state": "rejected", "code": "invalid_child_identity"}
    assert calls == []


@pytest.mark.parametrize("is_control", (False, True))
@bounded
async def test_task015_wake_reuses_registered_run_and_current_permission(tmp_path, monkeypatch, is_control):
    app, parent, child = host_application(tmp_path)
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    payload = {"session_id": "child", "run_id": "forged", "depth": 0, "permission_mode": "workspace-write"}
    result = await (app._control_host("agent_wake", payload) if is_control
        else app._driver_host(parent, "agent_wake", payload))
    assert result == {"state": "accepted"}
    assert calls[0][0] == "continue_agent" and calls[0][1]["session_id"] == "child"
    assert calls[0][2]["run_id"] == "old-run" and calls[0][2]["depth"] == 1
    assert calls[0][2]["turn_id"] != "old-turn" and calls[0][4] == "read-only"
    assert app._agents["child"]["identity"] == child


@bounded
async def test_child_turn_publishes_root_task_frame():
    child = TurnDriver(None, None, ImageBudget(()), identity={
        "session_id": "child", "turn_id": "turn-child", "root_session_id": "root"})
    child.publish({"kind": "event", "turn_id": "turn-child", "session_id": "root",
                   "root_session_id": "root", "name": "team/task"})
    assert child.facts[-1]["session_id"] == "root"
    with pytest.raises(ApplicationError) as error:
        child.publish({"kind": "event", "turn_id": "turn-child", "session_id": "other",
                       "root_session_id": "root"})
    assert error.value.code == "frame_identity_mismatch"


@bounded
async def test_wake_waits_until_the_session_turn_finishes(tmp_path, monkeypatch):
    app, _, child = host_application(tmp_path)
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    running = asyncio.Event()

    async def hold():
        await running.wait()

    task = asyncio.create_task(hold())
    app._turns["busy"] = SimpleNamespace(identity=dict(child), task=task)
    assert await app._control_host("agent_wake", {"session_id": "child"}) == {"state": "accepted"}
    assert calls == []
    running.set()
    await task
    await asyncio.sleep(0)
    assert len(calls) == 1 and calls[0][0] == "continue_agent" and calls[0][1]["session_id"] == "child"


@bounded
async def test_task015_driver_wake_rejects_foreign_tree(tmp_path, monkeypatch):
    app, parent, child = host_application(tmp_path)
    app._agents["child"]["identity"] = {**child, "root_session_id": "elsewhere"}
    monkeypatch.setattr(app, "_launch", lambda *args: pytest.fail("跨树不能启动"))
    assert await app._driver_host(parent, "agent_wake", {"session_id": "child"}) == {
        "state": "rejected", "code": "agent_not_found"}


@pytest.mark.parametrize("state", ("succeeded", "failed"))
@bounded
async def test_task015_every_child_turn_reports_current_run_to_lua(tmp_path, state):
    app, _, child = host_application(tmp_path)
    calls = []

    class Runtime:
        encode = staticmethod(lambda value: value)

        async def invoke(self, operation, payload, dispatch):
            calls.append((operation, payload))
            if operation == "complete_child":
                return {"is_settled": False}
            if state == "failed":
                raise ApplicationError("turn_failed")
            return {"state": "succeeded", "session_id": "child", "turn_id": "next-turn"}

    app._runtime = Runtime()
    identity = {**child, "turn_id": "next-turn", "run_id": "current-run"}
    _, task = app._launch("continue_agent", {"session_id": "child"}, identity, ImageBudget(()), "read-only")
    if state == "failed":
        with pytest.raises(ApplicationError, match="turn_failed"):
            await task
    else:
        assert (await task)["state"] == "succeeded"
    assert calls[-1][0] == "complete_child"
    assert calls[-1][1]["run_id"] == "current-run"
    assert calls[-1][1]["result"]["state"] == state


@bounded
async def test_task015_root_start_still_rejects_registered_child(tmp_path, monkeypatch):
    from dsh_lua import RunInput

    app, _, _ = host_application(tmp_path)
    app._is_turn_backend = True
    monkeypatch.setattr(app, "_launch", lambda *args: pytest.fail("公开根入口不得启动子"))
    with pytest.raises(ApplicationError, match="subagent_not_resumable"):
        await app.start_turn(RunInput("不能升级", session_id="child"))


@bounded
async def test_task015_cold_tree_registration_preserves_header_and_reuses_child(tmp_path):
    app, parent, child = host_application(tmp_path)
    headers = [dict(parent.identity, permission_mode="workspace-write"), dict(child, permission_mode="read-only")]
    tree = {"headers": headers, "events": []}
    app._agents.clear()

    async def load_tree(root_session_id):
        assert root_session_id == "parent"
        return tree

    app._store.load_tree = load_tree
    assert await app._control_host("storage_load_tree", {"root_session_id": "parent"}) == tree
    identity = await app._driver_host(parent, "child_identity", {"call_id": "new-call", "session_id": "child"})
    assert identity["session_id"] == "child" and identity["depth"] == 1
    assert identity["run_id"] != headers[1]["run_id"]
    assert headers[1]["run_id"] == "old-run" and headers[1]["parent_turn_id"] == "creation-turn"


@bounded
async def test_task015_child_start_requires_exact_reserved_identity_and_owner(tmp_path, monkeypatch):
    app, parent, _ = host_application(tmp_path)
    monkeypatch.setattr(app, "_launch", lambda *args: pytest.fail("篡改身份不得启动"))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "new-call", "session_id": "child"})
    forged = {**identity, "depth": 0}
    payload = {"identity": forged, "is_continuation": True, "permission_mode": "read-only"}
    assert await app._driver_host(parent, "child_start", payload) == {"state": "rejected", "code": "invalid_child_identity"}
    payload["identity"] = identity
    other = SimpleNamespace(**vars(parent))
    assert await app._driver_host(other, "child_start", payload) == {"state": "rejected", "code": "invalid_child_identity"}


@bounded
async def test_task015_sibling_source_keeps_targets_original_parent_and_depth(tmp_path):
    app, parent, child = host_application(tmp_path)
    sibling = SimpleNamespace(identity={**child, "session_id": "sibling", "turn_id": "sibling-turn"},
        permission_mode="read-only", is_interrupted=False)
    app._agents["sibling"] = {"identity": sibling.identity, "permission_mode": "read-only"}
    identity = await app._driver_host(sibling, "child_identity", {"call_id": "sibling-call", "session_id": "child"})
    assert identity["parent_session_id"] == parent.identity["session_id"] and identity["depth"] == 1
    assert identity["parent_turn_id"] == "sibling-turn" and identity["parent_call_id"] == "sibling-call"


@pytest.mark.parametrize("is_continuation", (False, True))
@bounded
async def test_task015_new_child_start_uses_existing_root_launch_protocol(tmp_path, monkeypatch, is_continuation):
    app, parent, _ = host_application(tmp_path)
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "create-call"})
    assert identity["session_id"] != "child" and identity["depth"] == 1
    assert await app._driver_host(parent, "child_start", {"identity": identity,
        "prompt": "初始输入", "permission_mode": "read-only", "is_continuation": is_continuation}) == {"state": "accepted"}
    assert calls[0][0] == ("continue_agent" if is_continuation else "start_turn")
    assert calls[0][1] == ({"prompt": "", "session_id": identity["session_id"]} if is_continuation
        else {"prompt": "初始输入", "session_id": None})


@pytest.mark.parametrize("operation", ("child_identity", "child_start", "agent_wake"))
@bounded
async def test_task015_closing_rejects_child_admission_and_wakes(tmp_path, monkeypatch, operation):
    app, parent, _ = host_application(tmp_path)
    monkeypatch.setattr(app, "_launch", lambda *args: pytest.fail("关闭后不得启动"))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "new-call", "session_id": "child"})
    app._closing = object()
    payload = {"call_id": "new-call", "session_id": "child", "identity": identity, "is_continuation": True}
    result = await app._driver_host(parent, operation, payload)
    assert result["state"] == "cancelled"


@pytest.mark.parametrize("mode", ("workspace-write", "read-only"))
@bounded
async def test_task015_continuation_permissions_preserve_original_ceiling(tmp_path, monkeypatch, mode):
    app, parent, child = host_application(tmp_path)
    app._agents["child"]["permission_mode"] = "workspace-write"
    narrowed = SimpleNamespace(identity={**child, "turn_id": "narrowed-turn"}, permission_mode="read-only")
    app._publish(narrowed, {"kind": "accepted", "session_id": "child", "turn_id": "narrowed-turn"})
    calls = []
    monkeypatch.setattr(app, "_launch", lambda *args: (None, calls.append(args)))
    identity = await app._driver_host(parent, "child_identity", {"call_id": "new-call", "session_id": "child"})
    assert await app._driver_host(parent, "child_start", {"identity": identity,
        "is_continuation": True, "permission_mode": mode}) == {"state": "accepted"}
    assert calls[0][4] == mode
