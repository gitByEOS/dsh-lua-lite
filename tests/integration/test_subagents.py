"""通过安装包公开接口验证异步委派、树收敛与真实工具隔离。"""

import asyncio
from collections import defaultdict

import pytest
from functools import wraps

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.application import Application
from dsh_lua.application.turn import TurnDriver
from dsh_lua.bootstrap import EmbeddedRuntime
from dsh_lua.host.tool_process import ToolProcesses


CHILD_PREFIX = "独立子任务："


def persistence_bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


async def interrupted_child_history(tmp_path):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path
    module_spec = spec_from_file_location("subagent_persistence_helpers", Path(__file__).with_name("test_persistence.py"))
    helpers = module_from_spec(module_spec)
    module_spec.loader.exec_module(helpers)
    workspace, home = tmp_path / "workspace", tmp_path / "home"
    workspace.mkdir()
    with helpers.Process(tmp_path, "execute", home=str(home), workspace=str(workspace),
                         children=["worker-a"], mode="active") as child:
        initial = child.receive("started")
        child.receive("active")
        before = await helpers.tree_events(home, initial["project_id"], initial["session_id"])
        child.kill()
    return helpers, workspace, home, initial, before


@persistence_bounded
async def test_ac_sa_009(tmp_path, monkeypatch):
    from dsh_lua.application.turn import TurnDriver
    helpers, workspace, home, initial, _ = await interrupted_child_history(tmp_path)
    attempts = []
    async def reject(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("恢复禁止发模型")
    monkeypatch.setattr(TurnDriver, "_open_model", reject)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace)) as app:
        await app.invoke("resume_session", {"session_id": initial["session_id"]})
    assert attempts == []
    facts = await helpers.tree_events(home, initial["project_id"], initial["session_id"])
    assert any(event["kind"] == "activation_finished" for event in facts)


@persistence_bounded
async def test_ac_sa_024(tmp_path):
    helpers, workspace, home, initial, before = await interrupted_child_history(tmp_path)
    old = [event for event in before if event["kind"] == "tool_result" and event["name"] == "subagent"]
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace)) as app:
        await app.invoke("resume_session", {"session_id": initial["session_id"]})
    facts = await helpers.tree_events(home, initial["project_id"], initial["session_id"])
    assert [event for event in facts if event["kind"] == "tool_result" and event["name"] == "subagent"] == old
    ended = [event for event in facts if event["kind"] == "activation_finished"]
    pending = [event for event in facts if event["kind"] == "inbox_pending"
               and event.get("source", {}).get("kind") == "subagent"]
    initial_messages = [event for event in facts if event["kind"] == "inbox_pending"
                        and event.get("source", {}).get("kind") == "agent-message"]
    assert len(initial_messages) == 1
    assert initial_messages[0]["source"]["sender_session_id"] == initial["session_id"]
    assert len(ended) == len(pending) == 1
    assert ended[0]["result"]["state"] == "cancelled"
    assert ended[0]["event_id"] < pending[0]["event_id"]
    assert ended[0]["source"]["run_id"] == pending[0]["source"]["run_id"]


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


async def reached(event):
    await asyncio.wait_for(event.wait(), 8)


def tool_calls(*calls):
    return {"kind": "tool_calls", "calls": list(calls)}


def delegation(name, *, call_id=None):
    return {"id": call_id or name, "name": "subagent", "arguments": {
        "description": "提取独立答案", "prompt": CHILD_PREFIX + name, "name": name,
    }}


def read_call(name):
    return {"id": name, "name": "read_file", "arguments": {"name": name}}


def tool_results(request):
    return [message for message in request["messages"] if message["role"] == "tool"]


def notifications(request):
    return [message for message in request["messages"]
            if message.get("source", {}).get("kind") == "subagent"]


def receipt(message, name):
    assert message["result"] == {"state": "succeeded", "value": {"kind": "activation", "name": name}}


async def tree_wait(app, handle):
    return await app.invoke("wait", {"session_id": handle.session_id})


async def observe_tree(app, handle, predicate):
    cursor, events = 0, []
    while True:
        observed = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": cursor})
        assert observed["cursor"] >= cursor
        cursor = observed["cursor"]
        events.extend(observed["events"])
        if predicate(events):
            return events
        assert not observed["is_settled"], "树已空闲但缺少预期事实"


async def relation(app, handle, call_id):
    return await app.invoke("get_delegation", {"parent_session_id": handle.session_id,
                                             "parent_turn_id": handle.turn_id, "call_id": call_id})


async def agents(app, handle):
    return (await app.invoke("list_agents", {"session_id": handle.session_id}))["agents"]


class Script:
    """模型屏障独立于模型槽、worker租约和能力许可。"""

    def __init__(self, names=("worker",), *, root_reply=None, child_reply=None):
        self.names = names
        self.root_reply = root_reply
        self.child_reply = child_reply
        self.roots = defaultdict(list)
        self.children = defaultdict(list)
        self.entered = defaultdict(asyncio.Event)
        self.release = defaultdict(asyncio.Event)
        self.closed = defaultdict(asyncio.Event)
        self.cleaning = defaultdict(asyncio.Event)
        self.cleanup_release = {}
        self.parent_continued = asyncio.Event()

    async def __call__(self, request):
        first = request["messages"][0]
        if first.get("source", {}).get("kind") != "agent-message":
            requests = self.roots[request["session_id"]]
            requests.append(request)
            if self.root_reply is not None:
                answer = await self.root_reply(request, len(requests))
            elif len(requests) == 1:
                answer = tool_calls(*(delegation(name) for name in self.names))
            else:
                self.parent_continued.set()
                answer = "父接纳子通知" if notifications(request) else "父首轮结束"
            yield answer
            return
        source = first["source"]
        assert first["role"] == "user"
        assert source["sender_name"] == "lead" and source["sender_session_id"] in self.roots
        assert source["target_session_id"] == request["session_id"] and source["message_id"]
        assert CHILD_PREFIX in first["text"]
        name = first["text"].split(CHILD_PREFIX, 1)[1].splitlines()[0]
        requests = self.children[name]
        requests.append(request)
        self.entered[name].set()
        try:
            if self.child_reply is None:
                await self.release[name].wait()
                answer = "子原始答案：" + name
            else:
                answer = await self.child_reply(request, len(requests))
            yield answer
        finally:
            self.cleaning[name].set()
            if name in self.cleanup_release:
                await self.cleanup_release[name].wait()
            self.closed[name].set()

    def finish(self):
        for event in (*self.release.values(), *self.cleanup_release.values()):
            event.set()


MODEL_SELECTION_OVERLAY = [{
    "op": "replace", "id": "tool-subagent", "plugin": "tool-subagent", "config": {"model_selection": True},
}]


def subagent_with_model(call_id, name, **extra):
    arguments = {"description": "子代理模型指定", "prompt": CHILD_PREFIX + name, "name": name, **extra}
    return {"id": call_id, "name": "subagent", "arguments": arguments}


@bounded
async def test_ac_sa_043():
    async def child(request, count):
        return "子已完成"

    script = Script(names=("worker", "plain"), child_reply=child)

    async def root(request, count):
        if count == 1:
            return tool_calls(
                subagent_with_model("bad-provider", "bad-a", provider="openai"),
                subagent_with_model("bad-effort", "bad-b", reasoning_effort="high"),
            )
        results = tool_results(request)
        if count == 2:
            assert len(results) == 2
            assert all(item["result"] == {"state": "failed", "code": "invalid_subagent_arguments"} for item in results)
            return tool_calls(subagent_with_model("good", "worker", provider="openai",
                model="child-model", reasoning_effort="low"))
        if count == 3:
            receipt(results[-1], "worker")
            await reached(script.entered["worker"])
            child_request = script.children["worker"][0]
            assert child_request.get("provider") == "openai" and child_request.get("model") == "child-model"
            assert child_request.get("reasoning_effort") == "low"
            return tool_calls(delegation("plain"))
        if count == 4:
            receipt(results[-1], "plain")
            await reached(script.entered["plain"])
            plain_request = script.children["plain"][0]
            assert "provider" not in plain_request and "model" not in plain_request
            assert "reasoning_effort" not in plain_request
            script.finish()
            return "模型指定透传已验收"

    script.root_reply = root
    spec = ApplicationSpec(model_transport=script, caller_overlay=MODEL_SELECTION_OVERLAY)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("验收子代理模型指定参数透传"))
        assert (await handle.result())["text"] == "模型指定透传已验收"
        await tree_wait(app, handle)


@bounded
async def test_ac_sa_006():
    async def child(request, count):
        return tool_calls(delegation("grandchild")) if count == 1 else "深度拒绝已接纳"

    script = Script(child_reply=child)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        root = await app.start_turn(RunInput("根任务"))
        assert (await tree_wait(app, root))["state"] == "succeeded"
        messages = tool_results(script.children["worker"][-1])
        assert messages[-1]["result"]["state"] == "failed"
        assert messages[-1]["result"]["code"] == "subagent_depth_limit"
        assert "grandchild" not in script.children
        listed = await agents(app, root)
        assert len(listed) == 2


@bounded
async def test_ac_sa_007(tmp_path, monkeypatch):
    (tmp_path / "visible").write_text("父可读，子不可读", encoding="utf-8")
    executed = []
    apply = ToolProcesses.apply

    async def track(self, operation, arguments):
        executed.append((operation, arguments["name"]))
        return await apply(self, operation, arguments)

    async def root(request, count):
        if count == 1:
            return tool_calls(read_call("visible"), delegation("worker"))
        return "父已完成"

    async def child(request, count):
        return tool_calls(read_call("visible")) if count == 1 else "权限拒绝已接纳"

    source = """
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins.child_policy = { setup = function(ctx)
    ctx:provide('permission_policy', function(request)
        local identity = host.await('turn.identity')
        if identity.depth == 1 and request.operation == 'read_file' then return 'deny' end
        return 'allow'
    end)
end }
return catalog
"""
    script = Script(root_reply=root, child_reply=child)
    monkeypatch.setattr(ToolProcesses, "apply", track)
    spec = ApplicationSpec(model_transport=script, workspace=tmp_path, catalog_source=source,
                           caller_overlay=[{"op": "replace", "id": "permission-policy", "plugin": "child_policy"}])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("父读取文件后委派"))
        await tree_wait(app, handle)
        assert executed == [("read_file", "visible")]
        child_relation = await relation(app, handle, "worker")
        history = await app.invoke("agent_history", {"session_id": child_relation["child_session_id"]})
        assert any(event.get("decision") == "deny" for event in history["events"])


@bounded
async def test_ac_sa_010(tmp_path):
    (tmp_path / "after_receipt").write_text("父继续真实工具", encoding="utf-8")
    parent_tool_done = asyncio.Event()

    async def root(request, count):
        if count == 1:
            return tool_calls(delegation("worker"))
        receipt(tool_results(request)[0], "worker")
        if notifications(request):
            return "父接纳子完成"
        assert not script.release["worker"].is_set()
        if count == 2:
            return tool_calls(read_call("after_receipt"))
        parent_tool_done.set()
        return "父工具已执行"

    script = Script(root_reply=root)
    async with open_application(ApplicationSpec(model_transport=script, workspace=tmp_path)) as app:
        handle = await app.start_turn(RunInput("先委派再继续工具"))
        try:
            await reached(script.entered["worker"])
            await reached(parent_tool_done)
            assert not script.closed["worker"].is_set()
            assert (await handle.result())["text"] == "父工具已执行"
        finally:
            script.finish()
        await tree_wait(app, handle)


@bounded
async def test_ac_sa_011():
    script = Script()
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("父私有上下文，不得自动复制"))
        try:
            await reached(script.entered["worker"])
            linked = await relation(app, handle, "worker")
            assert linked == await relation(app, handle, "worker")
            assert linked["parent_session_id"] == handle.session_id
            assert linked["parent_turn_id"] == handle.turn_id
            assert linked["call_id"] == "worker"
            assert linked["child_session_id"] != handle.session_id
            assert linked["root_session_id"] == handle.session_id and linked["run_id"]
            child = script.children["worker"][0]
            assert child["session_id"] == linked["child_session_id"]
            assert len([item for item in child["messages"] if item["role"] not in {"developer", "system"}]) == 1
            first = child["messages"][0]
            assert first["role"] == "user" and CHILD_PREFIX + "worker" in first["text"]
            assert "父私有上下文，不得自动复制" not in str(child["messages"])
            source = first["source"]
            assert source["kind"] == "agent-message" and source["message_id"]
            assert source["sender_session_id"] == handle.session_id and source["sender_name"] == "lead"
            assert source["target_session_id"] == linked["child_session_id"]
            tools = {tool["name"]: tool for tool in child["tools"]}
            assert "send_message" in tools["subagent"]["description"]
            assert set(tools["send_message"]["input_schema"]["properties"]) == {"agent", "message"}
            assert set(tools["send_message"]["input_schema"]["required"]) == {"agent", "message"}
            assert tools["send_message"]["input_schema"]["additionalProperties"] is False
            assert await relation(app, handle, "forged") is None
            assert len(await agents(app, handle)) == 2
        finally:
            script.finish()
        await tree_wait(app, handle)


@bounded
async def test_ac_sa_012(monkeypatch):
    parent_busy, child_completed = asyncio.Event(), asyncio.Event()
    release_parent = asyncio.Event()
    invoke = EmbeddedRuntime.invoke

    async def track_complete(self, operation, *args, **kwargs):
        result = await invoke(self, operation, *args, **kwargs)
        if operation == "complete_child":
            child_completed.set()
        return result

    monkeypatch.setattr(EmbeddedRuntime, "invoke", track_complete)

    async def root(request, count):
        if count == 1:
            return tool_calls(delegation("worker"))
        receipt(tool_results(request)[0], "worker")
        if count == 2:
            parent_busy.set()
            await release_parent.wait()
            return tool_calls(delegation("later"))
        assert len(notifications(request)) >= 1
        return "父运行中已接纳通知"

    script = Script(root_reply=root)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("运行中接纳通知"))
        try:
            await reached(parent_busy)
            script.release["worker"].set()
            await reached(child_completed)
            history = await app.invoke("agent_history", {"session_id": handle.session_id})
            assert len(history["inbox"]) == 1
            release_parent.set()
            script.release["later"].set()
            result = await tree_wait(app, handle)
            assert result["state"] == "succeeded"
            seen = script.roots[handle.session_id]
            source = notifications(seen[2])[0]["source"]
            linked = await relation(app, handle, "worker")
            assert source["child_session_id"] == linked["child_session_id"]
            assert source["run_id"] == linked["run_id"]
            assert all(tool_results(request)[0]["result"] == tool_results(seen[1])[0]["result"] for request in seen[1:])
        finally:
            release_parent.set()
            script.finish()


@bounded
async def test_ac_sa_013():
    script = Script()
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("父先空闲"))
        try:
            await reached(script.entered["worker"])
            assert (await handle.result())["text"] == "父首轮结束"
            assert not script.closed["worker"].is_set()
            script.release["worker"].set()
            final = await tree_wait(app, handle)
            assert final["text"] == "父接纳子通知"
            assert final["session_id"] == handle.session_id
            assert final["turn_id"] != handle.turn_id
            assert final["root_session_id"] == handle.session_id
            requests = script.roots[handle.session_id]
            assert len(requests) == 3 and len(notifications(requests[-1])) == 1
        finally:
            script.finish()


@bounded
async def test_ac_sa_014():
    names = tuple(f"active-{index}" for index in range(9))
    counts = defaultdict(int)
    continued = asyncio.Event()

    async def root(request, count):
        counts[request["turn_id"]] += 1
        last = next(item for item in reversed(request["messages"]) if item["role"] not in {"developer", "system"})
        if counts[request["turn_id"]] > 1 or last.get("source"):
            continued.set()
            return "本轮结束"
        selected = names if last["text"] == "默认八个活跃子" else (last["text"],)
        return tool_calls(*(delegation(name) for name in selected))

    script = Script(root_reply=root)
    async with open_application(ApplicationSpec(model_transport=script, max_parallel_model_calls=16)) as app:
        handle = await app.start_turn(RunInput("默认八个活跃子"))
        try:
            await reached(continued)
            messages = tool_results(script.roots[handle.session_id][1])
            assert len(messages) == 9
            for message, name in zip(messages[:8], names):
                receipt(message, name)
            assert messages[8]["result"]["state"] == "failed"
            assert messages[8]["result"]["code"] == "subagent_active_limit"
            assert await relation(app, handle, names[8]) is None
            await asyncio.gather(*(reached(script.entered[name]) for name in names[:8]))
            assert len(await agents(app, handle)) == 9
            for name in names[:8]:
                script.release[name].set()
            await tree_wait(app, handle)
            for index in range(17):
                name = f"reused-{index}"
                script.release[name].set()
                next_handle = await app.start_turn(RunInput(name, session_id=handle.session_id))
                await tree_wait(app, next_handle)
                assert (await relation(app, next_handle, name))["child_session_id"]
            assert len(await agents(app, handle)) == 26
        finally:
            script.finish()


@bounded
async def test_ac_sa_015(monkeypatch):
    child_start, allow_start = asyncio.Event(), asyncio.Event()
    dispatch = TurnDriver.dispatch
    starts = []

    async def hold(self, operation, payload):
        if operation == "child_start":
            starts.append(payload)
            child_start.set()
            await allow_start.wait()
        return await dispatch(self, operation, payload)

    per_turn = defaultdict(int)

    async def root(request, count):
        per_turn[request["turn_id"]] += 1
        last = next(item for item in reversed(request["messages"]) if item["role"] not in {"developer", "system"})
        if per_turn[request["turn_id"]] > 1 or last.get("source"):
            script.parent_continued.set()
            return "父轮结束"
        calls = (delegation("winner"), delegation("rejected")) if count == 1 else (delegation(last["text"]),)
        return tool_calls(*calls)

    script = Script(root_reply=root)
    script.cleanup_release["winner"] = asyncio.Event()
    monkeypatch.setattr(TurnDriver, "dispatch", hold)
    spec = ApplicationSpec(model_transport=script, caller_overlay=[{
        "op": "replace", "id": "subagent", "plugin": "subagent", "config": {"max_active_subagents": 1},
    }])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("争用最后一个名额"))
        try:
            await reached(child_start)
            assert len(starts) == 1
            allow_start.set()
            await reached(script.parent_continued)
            outcomes = [message["result"] for message in tool_results(script.roots[handle.session_id][1])]
            assert [outcome["state"] for outcome in outcomes].count("succeeded") == 1
            assert len(await agents(app, handle)) == 2
            script.release["winner"].set()
            await reached(script.cleaning["winner"])
            assert not script.closed["winner"].is_set()
            await handle.result()
            cleanup_turn = await app.start_turn(RunInput("cleanup-rejected", session_id=handle.session_id))
            await cleanup_turn.result()
            denied = tool_results(script.roots[handle.session_id][-1])[-1]["result"]
            assert denied == {"state": "failed", "code": "subagent_active_limit"}
            assert await relation(app, cleanup_turn, "cleanup-rejected") is None
            assert len(starts) == 1
            script.cleanup_release["winner"].set()
            await tree_wait(app, handle)
            script.release["after-cleanup"].set()
            after = await app.start_turn(RunInput("after-cleanup", session_id=handle.session_id))
            await tree_wait(app, after)
            assert (await relation(app, after, "after-cleanup"))["child_session_id"]
        finally:
            allow_start.set()
            script.finish()
        await tree_wait(app, handle)


@bounded
async def test_ac_sa_016(tmp_path, monkeypatch):
    for name in ("root_tool", "child_tool"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    root_capability, release_root, child_done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    operation = ToolProcesses._worker_operation
    exchange = ToolProcesses._exchange
    pids = set()
    active_capabilities, peak = 0, 0
    apply = ToolProcesses.apply

    async def gate(self, transaction, call):
        if call["arguments"].get("name") == "root_tool":
            root_capability.set()
            await release_root.wait()
        return await operation(self, transaction, call)

    async def track(self, process, request, kind):
        pids.add(process.pid)
        return await exchange(self, process, request, kind)

    async def capacity(self, kind, arguments):
        nonlocal active_capabilities, peak
        active_capabilities += 1
        peak = max(peak, active_capabilities)
        try:
            return await apply(self, kind, arguments)
        finally:
            active_capabilities -= 1

    async def root(request, count):
        return tool_calls(read_call("root_tool"), delegation("worker")) if count == 1 else "根已完成"

    async def child(request, count):
        if count == 1:
            await root_capability.wait()
            return tool_calls(read_call("child_tool"))
        assert tool_results(request)[-1]["result"]["state"] == "succeeded"
        child_done.set()
        return "子真实工具完成"

    script = Script(root_reply=root, child_reply=child)
    monkeypatch.setattr(ToolProcesses, "_worker_operation", gate)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    monkeypatch.setattr(ToolProcesses, "apply", capacity)
    spec = ApplicationSpec(model_transport=script, workspace=tmp_path, max_parallel_model_calls=1,
                           max_parallel_capability_calls=1, max_parallel_tool_calls=2)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("根子共享插件但独立推进"))
        try:
            await reached(child_done)
            assert not release_root.is_set()
            assert len(pids) == 2 and peak == 1
        finally:
            release_root.set()
        assert (await tree_wait(app, handle))["state"] == "succeeded"


@bounded
async def test_ac_sa_017():
    parent_busy = asyncio.Event()
    per_turn = defaultdict(int)

    async def root(request, count):
        per_turn[request["turn_id"]] += 1
        if notifications(request):
            return "通知已接纳"
        if per_turn[request["turn_id"]] == 1:
            name = "worker" if count == 1 else "sibling"
            return tool_calls(delegation(name))
        if count == 2:
            parent_busy.set()
            await asyncio.Future()
        return "父后续轮已结束"

    script = Script(root_reply=root)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("只中断当前父轮"))
        try:
            await reached(script.entered["worker"])
            await reached(parent_busy)
            assert await app.cancel_turn(handle.session_id, handle.turn_id)
            assert (await handle.result())["state"] == "cancelled"
            assert not script.closed["worker"].is_set()
            sibling_turn = await app.start_turn(RunInput("另一个来源轮", session_id=handle.session_id))
            await sibling_turn.result()
            await reached(script.entered["sibling"])
            stopping = asyncio.create_task(app.invoke("stop_descendants", {
                "session_id": handle.session_id, "turn_id": handle.turn_id,
            }))
            await reached(script.closed["worker"])
            assert await asyncio.wait_for(stopping, 4) is True
            assert not script.closed["sibling"].is_set()
            script.release["sibling"].set()
            await tree_wait(app, handle)
            sibling = await relation(app, sibling_turn, "sibling")
            assert sibling["result"]["state"] == "succeeded"
            stopped = await relation(app, handle, "worker")
            assert stopped["result"]["state"] == "cancelled"
        finally:
            script.finish()
        await tree_wait(app, handle)


@bounded
async def test_ac_sa_018(monkeypatch):
    registered, release_start = asyncio.Event(), asyncio.Event()
    dispatch = TurnDriver.dispatch

    async def gate(self, operation, payload):
        if operation == "child_start":
            registered.set()
            try:
                await asyncio.shield(release_start.wait())
            except asyncio.CancelledError:
                await release_start.wait()
        return await dispatch(self, operation, payload)

    stopping = asyncio.Event()
    control = Application._control_host

    async def mark_stop(self, operation, payload):
        result = await control(self, operation, payload)
        if operation == "stop_driver":
            stopping.set()
        return result

    script = Script()
    monkeypatch.setattr(TurnDriver, "dispatch", gate)
    monkeypatch.setattr(Application, "_control_host", mark_stop)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("关闭已登记但未开跑的子"))
        try:
            await reached(registered)
            stop = asyncio.create_task(app.invoke("stop_tree", {"session_id": handle.session_id}))
            await reached(stopping)
            assert not stop.done()
            release_start.set()
            assert await stop is True
            assert not script.children
            linked = await relation(app, handle, "worker")
            assert linked["state"] == "settled"
            assert linked["result"]["state"] == "cancelled"
            assert linked["result"]["code"] == "turn_cancelled"
        finally:
            release_start.set()
            script.finish()


@bounded
async def test_ac_sa_019(monkeypatch):
    occupying, release_slot, child_waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()
    child_admission, release_admission = asyncio.Event(), asyncio.Event()
    dispatch = TurnDriver.dispatch

    async def gate(self, operation, payload):
        if operation == "child_start":
            child_admission.set()
            await release_admission.wait()
        if operation == "model_open" and self.identity.get("depth") == 1:
            child_waiting.set()
        return await dispatch(self, operation, payload)

    async def root(request, count):
        text = request["messages"][0]["text"]
        if text == "占唯一模型槽":
            occupying.set()
            await release_slot.wait()
            return "占位释放"
        if text == "验证模型槽复用":
            return "模型槽未泄漏"
        return tool_calls(delegation("worker")) if count == 1 else "根继续"

    script = Script(root_reply=root)
    monkeypatch.setattr(TurnDriver, "dispatch", gate)
    async with open_application(ApplicationSpec(model_transport=script, max_parallel_model_calls=1)) as app:
        handle = await app.start_turn(RunInput("创建排队子"))
        try:
            await reached(child_admission)
            blocker = await app.start_turn(RunInput("占唯一模型槽"))
            await reached(occupying)
            release_admission.set()
            await reached(child_waiting)
            linked = await relation(app, handle, "worker")
            assert await app.invoke("interrupt_agent", {"session_id": linked["child_session_id"]})
            await observe_tree(app, handle, lambda events: any(e["kind"] == "terminal"
                               and e["session_id"] == linked["child_session_id"] for e in events))
            assert not script.children
            release_slot.set()
            await blocker.result()
            await tree_wait(app, handle)
            probe = await app.start_turn(RunInput("验证模型槽复用"))
            assert (await probe.result())["text"] == "模型槽未泄漏"
        finally:
            release_admission.set()
            release_slot.set()
            script.finish()


@bounded
async def test_ac_sa_020(monkeypatch):
    dispatch = TurnDriver.dispatch

    async def explode(self, operation, payload):
        if operation == "child_start":
            raise RuntimeError("不得泄漏的内部模型密钥")
        return await dispatch(self, operation, payload)

    script = Script()
    monkeypatch.setattr(TurnDriver, "dispatch", explode)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("宿主未知异常须脱敏"))
        await handle.result()
        frames = [frame async for frame in handle.frames()]
        outcomes = [frame["result"] for frame in frames if frame["kind"] == "tool_result"]
        assert outcomes == [{"state": "failed", "code": "host_operation_failed", "error_type": "RuntimeError"}]
        assert "不得泄漏" not in str(frames)
        assert await relation(app, handle, "worker") is None


@bounded
async def test_ac_sa_021():
    resumed, finish_resumed = asyncio.Event(), asyncio.Event()

    async def root(request, count):
        if count == 1:
            return tool_calls(delegation("worker"))
        if notifications(request):
            resumed.set()
            await finish_resumed.wait()
            if count == 3:
                return tool_calls(delegation("followup"))
            return "全部通知已接纳"
        return "首轮正常结束"

    script = Script(root_reply=root)
    script.cleanup_release["worker"] = asyncio.Event()
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("等待树水位稳定"))
        try:
            await reached(script.entered["worker"])
            await handle.result()
            waiter = asyncio.create_task(tree_wait(app, handle))
            script.release["worker"].set()
            await reached(script.cleaning["worker"])
            assert not waiter.done()
            script.cleanup_release["worker"].set()
            await reached(resumed)
            assert not waiter.done()
            finish_resumed.set()
            await reached(script.entered["followup"])
            assert not waiter.done()
            script.release["followup"].set()
            assert (await waiter)["text"] == "全部通知已接纳"
        finally:
            finish_resumed.set()
            script.finish()


@bounded
async def test_ac_sa_022():
    first_script, second_script = Script(), Script()
    async with open_application(ApplicationSpec(model_transport=first_script)) as first_app, \
            open_application(ApplicationSpec(model_transport=second_script)) as second_app:
        first = await first_app.start_turn(RunInput("第一树"))
        other = await first_app.start_turn(RunInput("同应用第二树"))
        second = await second_app.start_turn(RunInput("另一应用同名调用"))
        try:
            await first.result()
            await other.result()
            await second.result()
            first_relation = await relation(first_app, first, "worker")
            other_relation = await relation(first_app, other, "worker")
            second_relation = await relation(second_app, second, "worker")
            assert len({item["child_session_id"] for item in (first_relation, other_relation, second_relation)}) == 3
            assert await relation(second_app, first, "worker") is None
            try:
                await second_app.invoke("stop_tree", {"session_id": first.session_id})
            except ApplicationError as issue:
                assert issue.code == "agent_not_found"
            else:
                raise AssertionError("其他应用不得停止此树")
            old = first.frames()
            await anext(old)
            await old.aclose()
            first_script.finish()
            second_script.finish()
            final = await tree_wait(first_app, first)
            assert final["turn_id"] != first.turn_id
            await tree_wait(first_app, other)
            await tree_wait(second_app, second)
            events = await observe_tree(first_app, first, lambda items: any(e["kind"] == "inbox" for e in items))
            assert {e["root_session_id"] for e in events} == {first.session_id}
            assert all(e["session_id"] != other_relation["child_session_id"] for e in events)
        finally:
            first_script.finish()
            second_script.finish()


@bounded
async def test_ac_sa_023():
    requests = []

    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            yield tool_calls(delegation("unavailable"))
        else:
            assert tool_results(request)[-1]["result"] == {"state": "failed", "code": "unknown_tool"}
            yield "无提供方正常运行"

    spec = ApplicationSpec(model_transport=model, caller_overlay=[
        {"op": "remove", "id": "subagent-spawn-in-process"},
    ])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("不装本地子提供方"))
        assert (await handle.result())["text"] == "无提供方正常运行"
        observed = [frame async for frame in handle.frames()]
        model_input = next(frame for frame in observed if frame["kind"] == "model_input")
        assert "subagent" not in {tool["name"] for tool in model_input.get("tools", [])}
        assert await relation(app, handle, "unavailable") is None


@bounded
async def test_task010_repeated_creation_call_does_not_overwrite_child():
    second_call = asyncio.Event()

    async def root(request, count):
        if notifications(request):
            return "通知正常接纳"
        if count == 1:
            return tool_calls(delegation("worker", call_id="unique-source"))
        if count == 2:
            second_call.set()
            return tool_calls(delegation("overwrite", call_id="unique-source"))
        return "不应增加子会话"

    script = Script(root_reply=root)
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("重复call不得替换创建来源"))
        try:
            await reached(second_call)
            assert (await handle.result())["code"] == "invalid_tool_call"
            linked = await relation(app, handle, "unique-source")
            assert linked["name"] == "worker"
            assert linked["prompt"] == CHILD_PREFIX + "worker"
            await reached(script.entered["worker"])
            assert "overwrite" not in script.children
            assert len(await agents(app, handle)) == 2
            script.release["worker"].set()
            await tree_wait(app, handle)
            settled = await relation(app, handle, "unique-source")
            assert settled["child_session_id"] == linked["child_session_id"]
            assert settled["run_id"] == linked["run_id"]
        finally:
            script.finish()


@bounded
async def test_task010_stop_tree_waits_for_child_cleanup():
    script = Script()
    script.cleanup_release["worker"] = asyncio.Event()
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("整树停止等待子清理"))
        try:
            await reached(script.entered["worker"])
            await handle.result()
            stopping = asyncio.create_task(app.invoke("stop_tree", {"session_id": handle.session_id}))
            await reached(script.cleaning["worker"])
            assert not stopping.done()
            script.cleanup_release["worker"].set()
            assert await stopping is True
            child = await relation(app, handle, "worker")
            assert child["state"] == "settled" and child["result"]["state"] == "cancelled"
            observed = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": 0})
            assert observed["is_settled"]
            assert await app.invoke("stop_tree", {"session_id": handle.session_id}) is True
        finally:
            script.finish()


@bounded
async def test_task010_child_does_not_inherit_parent_one_time_approval():
    requests = []
    source = """
local catalog = require('profiles.backend')
catalog.plugins.every_model_approval = { setup = function(ctx)
    ctx:provide('permission_policy', function(request)
        return request.operation == 'model' and 'requires_approval' or 'allow'
    end)
end }
return catalog
"""

    async def model(request):
        requests.append(request)
        assert request["messages"][0]["text"] == "只批准父模型"
        if len(requests) == 1:
            yield tool_calls(delegation("worker"))
        else:
            yield "父完成"

    spec = ApplicationSpec(model_transport=model, catalog_source=source, caller_overlay=[
        {"op": "replace", "id": "permission-policy", "plugin": "every_model_approval"},
    ])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("只批准父模型"))
        observer = handle.frames()

        async def approve_parent():
            async for frame in observer:
                if frame["kind"] == "approval_requested":
                    assert await app.respond_approval(frame["request_id"], "allow")

        approvals = asyncio.create_task(approve_parent())
        try:
            await approvals
            linked = await relation(app, handle, "worker")
            await observe_tree(app, handle, lambda events: any(e["kind"] == "terminal"
                               and e["session_id"] == linked["child_session_id"] for e in events))
            history = await app.invoke("agent_history", {"session_id": linked["child_session_id"]})
            assert history["turns"][0]["state"] == "failed"
            assert any(event["kind"] == "terminal" and event["code"] == "permission_denied"
                       for event in history["events"])
            assert not any(event["kind"] == "approval_requested" for event in history["events"])
            assert len(requests) >= 2
        finally:
            await app.invoke("stop_tree", {"session_id": handle.session_id})


@bounded
async def test_task010_worker_module_cannot_select_native_subagent_backend(tmp_path):
    source = """
local catalog = require('profiles.backend')
catalog.plugins.worker_probe = { inject = { tools = true }, setup = function(ctx)
    ctx.tools:register(ctx, { name = 'worker_probe', description = '隔离worker探针',
        input_schema = { type = 'object' }, executor = { module = 'tools.native_probe', export = 'run' } })
end }
return catalog
"""
    requests = []

    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            yield tool_calls({"id": "native_forge", "name": "worker_probe", "arguments": {}})
        else:
            assert tool_results(request)[-1]["result"] == {"state": "failed", "code": "permission_denied"}
            yield "worker不能委派"

    module = """
return { run = function(_, api)
    return api.await('turn.child_start', { prompt = '不应启动', executor = { kind = 'lua' } })
end }
"""
    spec = ApplicationSpec(model_transport=model, workspace=tmp_path, catalog_source=source,
                           caller_overlay=[{"op": "replace", "id": "workspace-tools", "plugin": "worker_probe"}],
                           tool_modules={"tools.native_probe": module})
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("普通worker不得选择可信内部入口"))
        assert (await tree_wait(app, handle))["text"] == "worker不能委派"
        assert len(await agents(app, handle)) == 1


@bounded
async def test_task010_model_forged_subagent_identity_is_rejected():
    requests = []

    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            forged = delegation("forged")
            forged["arguments"]["identity"] = {"session_id": "假子", "root_session_id": "假根", "depth": 0}
            yield tool_calls(forged)
        else:
            assert tool_results(request)[-1]["result"] == {"state": "failed", "code": "invalid_subagent_arguments"}
            yield "模型不能自报宿主身份"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput("拒绝伪造委派身份"))
        assert (await tree_wait(app, handle))["text"] == "模型不能自报宿主身份"
        assert await relation(app, handle, "forged") is None
        assert len(await agents(app, handle)) == 1


@bounded
async def test_ac_sa_025(tmp_path, monkeypatch):
    (tmp_path / "slow_batch").write_text("同批真实慢工具", encoding="utf-8")
    slow_entered, release_slow, child_completed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    operation = ToolProcesses._worker_operation
    invoke = EmbeddedRuntime.invoke

    async def track_complete(self, name, *args, **kwargs):
        result = await invoke(self, name, *args, **kwargs)
        if name == "complete_child":
            child_completed.set()
        return result

    monkeypatch.setattr(EmbeddedRuntime, "invoke", track_complete)

    async def gate(self, transaction, call):
        if call["arguments"].get("name") == "slow_batch":
            slow_entered.set()
            await release_slow.wait()
        return await operation(self, transaction, call)

    async def root(request, count):
        if count == 1:
            return tool_calls(read_call("slow_batch"), delegation("worker"))
        results = tool_results(request)
        assert [message["tool_call_id"] for message in results] == ["slow_batch", "worker"]
        receipt(results[1], "worker")
        assert release_slow.is_set()
        assert len(notifications(request)) == 1
        positions = [request["messages"].index(message) for message in (*results, notifications(request)[0])]
        assert positions == sorted(positions)
        return "工具原序先提交，随后接纳通知"

    script = Script(root_reply=root)
    monkeypatch.setattr(ToolProcesses, "_worker_operation", gate)
    async with open_application(ApplicationSpec(model_transport=script, workspace=tmp_path)) as app:
        handle = await app.start_turn(RunInput("子先结束，同批慢工具仍阻塞"))
        try:
            await reached(slow_entered)
            script.release["worker"].set()
            await reached(child_completed)
            history = await app.invoke("agent_history", {"session_id": handle.session_id})
            assert len(history["inbox"]) == 1
            assert not any(event["kind"] == "inbox" for event in history["events"])
            assert len(script.roots[handle.session_id]) == 1
            release_slow.set()
            assert (await tree_wait(app, handle))["state"] == "succeeded"
        finally:
            release_slow.set()
            script.finish()


@bounded
async def test_qa010_child_session_cannot_resume_with_parent_authority(tmp_path):
    requests = []

    async def model(request):
        requests.append(request)
        if request["messages"][0]["text"].split("\n\n", 1)[0] == CHILD_PREFIX + "worker":
            yield "只读子任务结束"
        elif len([item for item in request["messages"] if item["role"] not in {"developer", "system"}]) == 1:
            yield tool_calls(delegation("worker"))
        else:
            yield "父完成"

    source = """
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins.once_spawn = { inject = { subagent = true }, setup = function(ctx)
    ctx.subagent:register_provider(ctx, 'spawn', { start = function(request)
        return host.await('turn.child_start', request)
    end })
end }
return catalog
"""
    spec = ApplicationSpec(model_transport=model, workspace=tmp_path, permission_mode="workspace-write",
                           catalog_source=source, caller_overlay=[
                               {"op": "replace", "id": "subagent", "plugin": "subagent",
                                "config": {"permission_mode": "read-only"}},
                               {"op": "replace", "id": "subagent-spawn-in-process", "plugin": "once_spawn"},
                           ])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("创建只读子"))
        await tree_wait(app, handle)
        linked = await relation(app, handle, "worker")
        child_request = next(request for request in requests if request["session_id"] == linked["child_session_id"])
        child_messages = [item for item in child_request["messages"] if item["role"] not in {"developer", "system"}]
        assert len(child_messages) == 1 and child_messages[0]["role"] == "user"
        assert child_messages[0]["text"].split("\n\n", 1)[0] == CHILD_PREFIX + "worker"
        assert "结果和相关证据" in child_messages[0]["text"]
        descriptor = {tool["name"]: tool for tool in requests[0]["tools"]}["subagent"]
        assert "只执行一次任务" in descriptor["description"] and "send_message" not in descriptor["description"]
        before = len(requests)
        with pytest.raises(ApplicationError) as rejected:
            await app.invoke("send_message", {"session_id": handle.session_id,
                                             "agent": "worker", "message": "一次性子不得再次执行"})
        assert rejected.value.code == "subagent_not_resumable"
        assert await relation(app, handle, "worker") == linked
        try:
            await app.start_turn(RunInput("以子会话继续并写文件", session_id=linked["child_session_id"]))
        except ApplicationError as error:
            assert error.code == "subagent_not_resumable"
        else:
            raise AssertionError("根入口不得借父应用权限续子轮")
        assert len(requests) == before
        assert not list(tmp_path.iterdir())
        child = next(item for item in await agents(app, handle) if item["session_id"] == linked["child_session_id"])
        assert child["depth"] == 1 and child["root_session_id"] == handle.session_id


@pytest.mark.parametrize("phase", ("before_identity", "child_identity", "child_start"))
@bounded
async def test_qa010_stop_descendants_waits_for_pending_creation(monkeypatch, phase):
    pending, release_start, stop_seen = asyncio.Event(), asyncio.Event(), asyncio.Event()
    dispatch, control = TurnDriver.dispatch, Application._control_host

    async def gate(self, operation, payload):
        if phase == "before_identity" and operation == "child_identity":
            pending.set()
            await release_start.wait()
            return await dispatch(self, operation, payload)
        if phase == "child_identity":
            result = await dispatch(self, operation, payload)
            if operation == phase:
                pending.set()
                await release_start.wait()
            return result
        if operation == phase:
            pending.set()
            await release_start.wait()
        return await dispatch(self, operation, payload)

    async def mark(self, operation, payload):
        if operation == "child_wait":
            stop_seen.set()
        result = await control(self, operation, payload)
        return result

    monkeypatch.setattr(TurnDriver, "dispatch", gate)
    monkeypatch.setattr(Application, "_control_host", mark)
    script = Script()
    async with open_application(ApplicationSpec(model_transport=script)) as app:
        handle = await app.start_turn(RunInput("停止已登记来源"))
        try:
            await reached(pending)
            stopping = asyncio.create_task(app.invoke("stop_descendants", {
                "session_id": handle.session_id, "turn_id": handle.turn_id,
            }))
            await reached(stop_seen)
            assert not stopping.done()
            release_start.set()
            assert await stopping is True
            linked = await relation(app, handle, "worker")
            assert linked["state"] == "settled" and linked["result"]["state"] == "cancelled"
            assert not script.children
            await tree_wait(app, handle)
        finally:
            release_start.set()
            script.finish()


@bounded
async def test_qa010_stop_descendants_does_not_wait_parent_native_tool():
    slow_entered, release_slow = asyncio.Event(), asyncio.Event()
    source = """
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins.slow_native = { inject = { tools = true }, setup = function(ctx)
    ctx.tools:register(ctx, { name = 'slow_native', description = '独立计算',
        input_schema = { type = 'object' }, executor = { kind = 'lua' } }, function()
        host.await('fixture.native_wait')
        return { state = 'succeeded', value = '普通工具完成' }
    end)
end }
catalog.plugins.allow_fixture = { setup = function(ctx)
    ctx:provide('permission_policy', function() return 'allow' end)
end }
return catalog
"""

    async def hold(_):
        slow_entered.set()
        await release_slow.wait()

    async def root(request, count):
        if count == 1:
            return tool_calls(delegation('worker'), {"id": "ordinary", "name": "slow_native", "arguments": {}})
        return "父完成"

    script = Script(root_reply=root)
    spec = ApplicationSpec(model_transport=script, catalog_source=source,
                           caller_overlay=[{"op": "replace", "id": "workspace-tools", "plugin": "slow_native"},
                                           {"op": "replace", "id": "permission-policy", "plugin": "allow_fixture"}],
                           host_operations={"fixture.native_wait": hold})
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("只停子，不等普通可信工具"))
        try:
            await reached(slow_entered)
            await reached(script.entered['worker'])
            assert await asyncio.wait_for(app.invoke("stop_descendants", {
                "session_id": handle.session_id, "turn_id": handle.turn_id,
            }), 3) is True
            linked = await relation(app, handle, 'worker')
            assert linked['state'] == 'settled' and linked['result']['state'] == 'cancelled'
            assert not release_slow.is_set()
        finally:
            release_slow.set()
            script.finish()
        assert (await tree_wait(app, handle))["state"] == "succeeded"
