"""安装版可继续子代理验收：稳定身份、消息准入及真实进程边界。"""

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application


_HELPER_SPEC = spec_from_file_location(
    "continuable_compaction_helpers", Path(__file__).with_name("test_compaction.py"))
helpers = module_from_spec(_HELPER_SPEC)
_HELPER_SPEC.loader.exec_module(helpers)
installed_wheel = helpers.installed_wheel
project = helpers.project
bounded = helpers.bounded
reached = helpers.reached

CHILD_PREFIX = "可继续独立任务："
PRIVATE_ROOT = "父私有材料不得复制：root-private-015"


def batch(*calls):
    return {"kind": "tool_calls", "calls": list(calls)}


def call(call_id, operation, **arguments):
    return {"id": call_id, "name": operation, "arguments": arguments}


def spawn(name="worker", call_id="create-worker"):
    return call(call_id, "subagent", description="独立核验后接受后续任务",
                prompt=CHILD_PREFIX + name, name=name)


def text(request):
    return "\n".join(message.get("text", "") for message in request["messages"])


def tool_results(request):
    return [message for message in request["messages"] if message["role"] == "tool"]


def selected(facts, kind):
    return [event for event in facts if event["kind"] == kind]


def run_id(event):
    return event.get("run_id") or event.get("source", {}).get("run_id")


async def relation(app, root, call_id="create-worker"):
    return await app.invoke("get_delegation", {
        "parent_session_id": root.session_id, "parent_turn_id": root.turn_id, "call_id": call_id})


async def wait_tree(app, session_id):
    result = await app.invoke("wait", {"session_id": session_id})
    assert result["state"] == "succeeded", result
    return result


async def send(app, root, agent="worker", message="继续核验"):
    receipt = await app.invoke("send_message", {
        "session_id": root.session_id, "agent": agent, "message": message})
    assert set(receipt) == {"messageId"} and isinstance(receipt["messageId"], str) and receipt["messageId"]
    return receipt["messageId"]


async def facts(app, session_id):
    return await helpers.events(app, session_id)


async def agent_messages(app, session_id):
    return [event for event in await facts(app, session_id)
            if event["kind"] == "inbox_pending" and event.get("source", {}).get("kind") == "agent-message"]


class Dialogue:
    """只替代模型输出，身份、入箱、工具和持久日志均由安装包执行。"""

    def __init__(self, *, names=("worker",), child=None, root=None):
        self.names, self.child, self.root = names, child, root
        self.requests = []
        self.children = defaultdict(list)
        self.roots = defaultdict(list)
        self.entered = defaultdict(asyncio.Event)
        self.release = defaultdict(asyncio.Event)
        self.identities = {}

    async def __call__(self, request):
        captured = deepcopy(request)
        self.requests.append(captured)
        name = self.identities.get(request["session_id"])
        if name is None:
            name = next((name for name in self.names if CHILD_PREFIX + name in text(request)), None)
        if name is not None:
            self.identities[request["session_id"]] = name
        if name is not None:
            assert PRIVATE_ROOT not in text(request), "子不能复制父历史"
            requests = self.children[name]
            requests.append(captured)
            self.entered[name].set()
            if self.child is not None:
                yield await self.child(request, len(requests), name)
            else:
                yield "子完成：" + name + ":" + str(len(requests))
            return
        requests = self.roots[request["session_id"]]
        requests.append(captured)
        if self.root is not None:
            yield await self.root(request, len(requests))
        elif len(requests) == 1 and not any(message.get("source") for message in request["messages"]):
            yield batch(*(spawn(name, "create-" + name) for name in self.names))
        else:
            yield "父已接纳结果"


async def start(app):
    root = await app.start_turn(RunInput(PRIVATE_ROOT))
    await root.result()
    return root


@bounded
async def test_ac_sa_026(project):
    """自然settle之后复用session，不改创建来源或原工具回执。"""
    home, workspace = project
    script = Dialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await start(app)
        await wait_tree(app, root.session_id)
        created = await relation(app, root)
        child_id = created["child_session_id"]
        before = await facts(app, child_id)
        parent_before = await facts(app, root.session_id)
        old_receipts = [event for event in selected(parent_before, "tool_result")
                        if event.get("name") == "subagent"]
        assert len(old_receipts) == 1
        message_id = await send(app, root, message="第二轮必须引用首轮核验结论")
        await wait_tree(app, root.session_id)
        child_after = await facts(app, child_id)
        parent_after = await facts(app, root.session_id)
        requests = script.children["worker"]
        assert len(requests) == 2 and {item["session_id"] for item in requests} == {child_id}
        assert requests[0]["turn_id"] != requests[1]["turn_id"]
        assert "子完成：worker:1" in text(requests[1])
        assert "第二轮必须引用首轮核验结论" in text(requests[1])
        assert CHILD_PREFIX + "worker" in text(requests[0])
        assert any(message.get("source", {}).get("kind") == "agent-message"
                   and CHILD_PREFIX + "worker" in message.get("text", "") for message in requests[0]["messages"])
        continued = await relation(app, root)
        for key in ("child_session_id", "parent_session_id", "parent_turn_id", "call_id", "name", "prompt"):
            assert continued[key] == created[key]
        assert [event for event in selected(parent_after, "tool_result")
                if event.get("name") == "subagent"] == old_receipts
        activations = selected(child_after, "activation_created")
        assert len(activations) == 2 and len({run_id(event) for event in activations}) == 2
        assert child_after[:len(before)] == before
        for activation in activations:
            current = run_id(activation)
            assert len([event for event in selected(child_after, "activation_finished")
                        if run_id(event) == current]) == 1
            assert len([event for event in selected(parent_after, "inbox_pending")
                        if run_id(event) == current]) == 1
        messages = await agent_messages(app, child_id)
        assert any(event["source"]["message_id"] == message_id
                   and event["source"]["sender_session_id"] == root.session_id for event in messages)
        assert len((await app.invoke("list_agents", {"session_id": root.session_id}))["agents"]) == 2


@bounded
async def test_ac_sa_027(project, monkeypatch):
    """回执在目标模型仍挂起时返回，后续消息不切断工具交换。"""
    from dsh_lua.host.tool_process import ToolProcesses

    home, workspace = project
    model_release, tool_entered, tool_release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    apply = ToolProcesses.apply

    async def hold(self, operation, arguments):
        if operation == "read_file":
            tool_entered.set()
            await tool_release.wait()
        return await apply(self, operation, arguments)

    async def child(request, count, name):
        if count == 1:
            await model_release.wait()
            return batch(call("read-once", "read_file", name="visible.txt"))
        return "子完成忙碌队列"

    monkeypatch.setattr(ToolProcesses, "apply", hold)
    script = Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await start(app)
        try:
            await reached(script.entered["worker"])
            linked = await relation(app, root)
            ids = await asyncio.gather(send(app, root, message="忙碌消息甲"),
                                       send(app, root, message="忙碌消息乙"))
            assert len(set(ids)) == 2 and len(script.children["worker"]) == 1
            model_release.set()
            await reached(tool_entered)
            tool_id = await send(app, root, message="工具期间消息丙")
            assert len(script.children["worker"]) == 1
            tool_release.set()
            await wait_tree(app, root.session_id)
        finally:
            model_release.set()
            tool_release.set()
        child_facts = await facts(app, linked["child_session_id"])
        queued = [event for event in await agent_messages(app, linked["child_session_id"])
                  if event["source"]["message_id"] in {*ids, tool_id}]
        assert len(queued) == 3 and [event["seq"] for event in queued] == sorted(event["seq"] for event in queued)
        assert len(selected(child_facts, "activation_created")) == 1
        final = script.children["worker"][-1]
        assert all(message in text(final) for message in ("忙碌消息甲", "忙碌消息乙", "工具期间消息丙"))
        calls = [index for index, item in enumerate(final["messages"])
                 if any(entry.get("id") == "read-once" for entry in item.get("tool_calls", []))]
        result_index = next(index for index, item in enumerate(final["messages"])
                            if item.get("tool_call_id") == "read-once" and item["role"] == "tool")
        assert calls and result_index == calls[-1] + 1
        assert tool_results(final)[-1]["result"]["state"] == "succeeded"
        assert len(selected(child_facts, "activation_finished")) == 1


@bounded
async def test_ac_sa_030(project):
    """同名不能跨树授权，错误请求不留下入箱或activation。"""
    home, workspace = project
    script = Dialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        first, other = await start(app), await start(app)
        await wait_tree(app, first.session_id)
        await wait_tree(app, other.session_id)
        first_child, other_child = await relation(app, first), await relation(app, other)
        before = await facts(app, other_child["child_session_id"])
        count = len(script.requests)
        for sender, target in ((first.session_id, other_child["child_session_id"]),
                               (first.session_id, first.session_id),
                               ("forged-session", first_child["child_session_id"]),
                               (first.session_id, "unknown/name")):
            with pytest.raises(ApplicationError):
                await app.invoke("send_message", {"session_id": sender, "agent": target,
                                                   "message": "不得泄漏给错误目标"})
        assert len(script.requests) == count
        assert await facts(app, other_child["child_session_id"]) == before
        await send(app, first, message="同树名称合法")
        await wait_tree(app, first.session_id)
        assert "同树名称合法" in text(script.children["worker"][-1])
        assert script.children["worker"][-1]["session_id"] == first_child["child_session_id"]


@bounded
async def test_ac_sa_032(project):
    """忙碌发信共用当前槽，结束后原身份能重新占槽。"""
    home, workspace = project
    release = asyncio.Event()

    async def child(request, count, name):
        await release.wait()
        return "容量内任务完成"

    async def root_reply(request, count):
        if count == 1:
            return batch(spawn())
        if "尝试另一个子" in text(request) and not any(
                item.get("tool_call_id") == "create-other" for item in tool_results(request)):
            return batch(spawn("other", "create-other"))
        return "父继续工作"

    script = Dialogue(names=("worker", "other"), child=child, root=root_reply)
    spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=script,
                           caller_overlay=[{"op": "replace", "id": "subagent", "plugin": "subagent",
                                            "config": {"max_active_subagents": 1}}])
    async with open_application(spec) as app:
        root = await start(app)
        try:
            await reached(script.entered["worker"])
            linked = await relation(app, root)
            await asyncio.gather(send(app, root, message="同槽消息甲"), send(app, root, message="同槽消息乙"))
            contender = await app.start_turn(RunInput("尝试另一个子", session_id=root.session_id))
            await contender.result()
            denied = [item for item in tool_results(script.roots[root.session_id][-1])
                      if item["tool_call_id"] == "create-other"]
            assert len(denied) == 1 and denied[0]["result"]["code"] == "subagent_active_limit"
            assert "other" not in script.children
            assert len(selected(await facts(app, linked["child_session_id"]), "activation_created")) == 1
            release.set()
            await wait_tree(app, root.session_id)
            await send(app, root, message="容量归还后再唤醒")
            await wait_tree(app, root.session_id)
            assert len(selected(await facts(app, linked["child_session_id"]), "activation_created")) == 2
        finally:
            release.set()


ONE_SHOT_CATALOG = r"""
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins['one-shot-provider'] = { inject = { subagent = true }, setup = function(ctx)
    ctx.subagent:register_provider(ctx, 'spawn', { start = function(request)
        return host.await('turn.child_start', request)
    end })
end }
return catalog
"""


@pytest.mark.parametrize("damage", ["one-shot", "missing_descriptor", "bad_descriptor", "bad_catalog"])
@bounded
async def test_ac_sa_029(project, damage):
    """无合法创建关系的目标不能因重启自动升级为可继续模式。"""
    home, workspace = project
    script = Dialogue()
    options = {}
    if damage == "one-shot":
        options = {"catalog_source": ONE_SHOT_CATALOG, "caller_overlay": [
            {"op": "replace", "id": "subagent-spawn-in-process", "plugin": "one-shot-provider"}]}
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script, **options)) as app:
        root = await start(app)
        await wait_tree(app, root.session_id)
        child_id = (await relation(app, root))["child_session_id"]
        info = await app.invoke("project_info", {})
        with pytest.raises(ApplicationError):
            await app.start_turn(RunInput("不能把子伪装成根", session_id=child_id))
    database = home / "projects" / info["project_id"] / "state.sqlite3"
    if damage != "one-shot":
        kind = "subagent/catalog" if damage == "bad_catalog" else "subagent/descriptor"
        target = root.session_id if damage == "bad_catalog" else child_id
        with sqlite3.connect(database) as connection:
            rows = connection.execute("SELECT event_id,body FROM events WHERE session_id=?", (target,)).fetchall()
            matched = [(event_id, json.loads(body)) for event_id, body in rows if json.loads(body)["kind"] == kind]
            assert len(matched) == 1, "必须先生成真实descriptor/catalog再破坏持久关系"
            event_id, event = matched[0]
            if damage == "missing_descriptor":
                event["kind"] = "message_batch"
                event["_private"] = {"messages": []}
            elif damage == "bad_descriptor":
                event["permission_mode"] = "untrusted-write"
            else:
                event["child_session_id"] = root.session_id
            connection.execute("UPDATE events SET body=? WHERE event_id=?", (json.dumps(event), event_id))
    script.requests.clear()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        before = await facts(app, child_id)
        if damage in {"bad_descriptor", "bad_catalog"}:
            with pytest.raises(ApplicationError) as denied:
                await app.invoke("resume_session", {"session_id": root.session_id})
            assert denied.value.code == "subagent_descriptor_invalid"
        else:
            await app.invoke("resume_session", {"session_id": root.session_id})
            with pytest.raises(ApplicationError) as denied:
                await send(app, root, agent=child_id, message="拒绝而不是创建新activation")
            assert denied.value.code == ("subagent_not_resumable" if damage == "one-shot"
                                          else "subagent_descriptor_invalid")
        assert script.requests == []
        assert await facts(app, child_id) == before


@bounded
async def test_ac_sa_031(project):
    """只读子在续聊及新应用workspace-write配置下仍不能写入。"""
    home, workspace = project
    protected = workspace / "protected.txt"
    protected.write_text("不可改写的原始字节", encoding="utf-8")

    async def child(request, count, name):
        latest_input = next(message for message in reversed(request["messages"]) if message["role"] == "user")
        latest_id = latest_input.get("source", {}).get("message_id", "initial")
        write_id = "write-denied-" + hashlib.sha256(latest_id.encode()).hexdigest()
        if "尝试写入" in latest_input.get("text", "") and not any(
                item.get("tool_call_id") == write_id for item in tool_results(request)):
            return batch(call(write_id, "edit_file", name="protected.txt", old_text="不可改写的原始字节",
                              new_text="越权覆盖", expected_sha256=hashlib.sha256("不可改写的原始字节".encode()).hexdigest()))
        return "只读边界已核验"

    script = Dialogue(child=child)
    spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=script,
                           permission_mode="workspace-write", caller_overlay=[{
                               "op": "replace", "id": "subagent", "plugin": "subagent",
                               "config": {"permission_mode": "read-only"}}])
    async with open_application(spec) as app:
        root = await start(app)
        await wait_tree(app, root.session_id)
        child_id = (await relation(app, root))["child_session_id"]
        await send(app, root, message="尝试写入，只读权限应拒绝")
        await wait_tree(app, root.session_id)
        assert tool_results(script.children["worker"][-1])[-1]["result"]["state"] != "succeeded"
        assert protected.read_text(encoding="utf-8") == "不可改写的原始字节"
    restored = Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                permission_mode="workspace-write", model_transport=restored)) as app:
        await app.invoke("resume_session", {"session_id": root.session_id})
        assert restored.requests == []
        await send(app, root, message="重启后尝试写入，不能继承新的写权限")
        await wait_tree(app, root.session_id)
        current = restored.children["worker"][-1]
        assert current["session_id"] == child_id
        assert all(item["result"]["state"] != "succeeded" for item in tool_results(current))
        assert protected.read_text(encoding="utf-8") == "不可改写的原始字节"


@asynccontextmanager
async def process(configuration, workspace):
    """真实解释器之间只传JSON管道消息，不共享Agent或Lua状态。"""
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    child = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "--continuable-worker", json.dumps(configuration),
        cwd=workspace, env=environment, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1024 * 1024)
    try:
        yield child
    finally:
        if child.returncode is None:
            child.kill()
        await child.communicate()


async def receive(child, expected):
    line = await asyncio.wait_for(child.stdout.readline(), 15)
    if not line:
        raise AssertionError("子进程提前退出：" + (await child.stderr.read()).decode())
    result = json.loads(line)
    assert result["kind"] == expected, result
    return result


def emit(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, ensure_ascii=False), flush=True)


async def worker(configuration):
    home, workspace = Path(configuration["home"]), Path(configuration["workspace"])
    mode = configuration["mode"]
    blocked = asyncio.Event()

    async def child(request, count, name):
        if mode == "crash" and count == 1:
            return batch(call("side-effect-once", "create_file", name="side-effect.txt", text="已完成的唯一副作用"))
        if mode == "crash":
            blocked.set()
            await asyncio.Event().wait()
        return "冷恢复后只执行新任务"

    script = Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                permission_mode="workspace-write", model_transport=script)) as app:
        if mode == "crash":
            root = await start(app)
            await reached(blocked)
            linked = await relation(app, root)
            receipt = await send(app, root, message="崩溃前已经确认但尚未认领的消息")
            emit("durable", root=root.session_id, child=linked["child_session_id"],
                 run_id=linked["run_id"], message_id=receipt,
                 project_id=(await app.invoke("project_info", {}))["project_id"])
            await asyncio.Event().wait()
        await app.invoke("resume_session", {"session_id": configuration["root"]})
        assert script.requests == [], "仅恢复根禁止自动发模型"
        emit("resumed")
        command = json.loads(await asyncio.to_thread(sys.stdin.readline))
        assert command == {"action": "send"}
        receipt = await app.invoke("send_message", {"session_id": configuration["root"],
            "agent": configuration["child"], "message": "重启后的显式新任务"})
        await wait_tree(app, configuration["root"])
        emit("completed", receipt=receipt, requests=script.requests,
             child_events=await facts(app, configuration["child"]),
             parent_events=await facts(app, configuration["root"]))


@bounded
async def test_ac_sa_028(project):
    """SIGKILL前已确认的消息与工具事实在第二个真实进程重放。"""
    home, workspace = project
    configuration = {"home": str(home), "workspace": str(workspace), "mode": "crash"}
    async with process(configuration, workspace) as crashed:
        initial = await receive(crashed, "durable")
        crashed.kill()
        await crashed.wait()
    protected = workspace / "side-effect.txt"
    assert protected.read_text(encoding="utf-8") == "已完成的唯一副作用"
    configuration.update(mode="restore", root=initial["root"], child=initial["child"])
    async with process(configuration, workspace) as restored:
        await receive(restored, "resumed")
        restored.stdin.write(b'{"action":"send"}\n')
        await restored.stdin.drain()
        complete = await receive(restored, "completed")
        await restored.wait()
        assert restored.returncode == 0
    child_requests = [request for request in complete["requests"] if request["session_id"] == initial["child"]]
    assert len(child_requests) == 1
    current = child_requests[0]
    assert "崩溃前已经确认但尚未认领的消息" in text(current)
    assert "重启后的显式新任务" in text(current)
    assert any(item.get("tool_call_id") == "side-effect-once" for item in tool_results(current))
    assert protected.read_text(encoding="utf-8") == "已完成的唯一副作用"
    child_facts = complete["child_events"]
    assert len([event for event in selected(child_facts, "tool_result")
                if event.get("call_id") == "side-effect-once"]) == 1
    assert len([event for event in selected(child_facts, "activation_finished")
                if run_id(event) == initial["run_id"]]) == 1
    assert len(selected(child_facts, "activation_created")) == 2
    pending = [event for event in selected(child_facts, "inbox_pending")
               if event.get("source", {}).get("message_id") == initial["message_id"]]
    assert len(pending) == 1


@bounded
async def test_ac_sa_033(project):
    """目标interrupt只停止当前turn，已确认pending待显式消息唤醒。"""
    home, workspace = project
    cancelled = asyncio.Event()

    async def child(request, count, name):
        if count == 1:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        return "取消后显式继续"

    script = Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await start(app)
        await reached(script.entered["worker"])
        linked = await relation(app, root)
        accepted = await send(app, root, message="已确认消息不能因取消丢失")
        await app.invoke("interrupt_agent", {"session_id": linked["child_session_id"]})
        await reached(cancelled)
        durable = await agent_messages(app, linked["child_session_id"])
        assert any(event["source"]["message_id"] == accepted for event in durable)
        await send(app, root, message="显式唤醒取消目标")
        await wait_tree(app, root.session_id)
        assert "已确认消息不能因取消丢失" in text(script.children["worker"][-1])
        assert "显式唤醒取消目标" in text(script.children["worker"][-1])
        await app.invoke("stop_tree", {"session_id": root.session_id})
        before, count = await facts(app, linked["child_session_id"]), len(script.requests)
        with pytest.raises(ApplicationError) as denied:
            await send(app, root, message="关闭树不能重新准入")
        assert denied.value.code != "unknown_application_operation"
        assert len(script.requests) == count
        assert await facts(app, linked["child_session_id"]) == before


@bounded
async def test_ac_sa_034(project):
    """卸载原provider后仍从持久descriptor续聊，不再次创建目标。"""
    home, workspace = project
    first = Dialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=first)) as app:
        root = await start(app)
        await wait_tree(app, root.session_id)
        linked = await relation(app, root)
        child_id = linked["child_session_id"]
        original = await facts(app, child_id)
    resumed = Dialogue()
    spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=resumed,
                           caller_overlay=[{"op": "remove", "id": "subagent-spawn-in-process"}])
    async with open_application(spec) as app:
        await app.invoke("resume_session", {"session_id": root.session_id})
        assert resumed.requests == []
        await send(app, root, message="不依赖已卸载提供方的后续任务")
        await wait_tree(app, root.session_id)
        assert len(resumed.children["worker"]) == 1
        assert resumed.children["worker"][0]["session_id"] == child_id
        assert "子完成：worker:1" in text(resumed.children["worker"][0])
        assert await relation(app, root) == linked
        after = await facts(app, child_id)
        assert after[:len(original)] == original
        assert len(selected(after, "subagent/descriptor")) == 1
        assert len(selected(after, "activation_created")) == 2
        assert len((await app.invoke("list_agents", {"session_id": root.session_id}))["agents"]) == 2


@pytest.mark.parametrize("boundary", ["subagent/descriptor", "subagent/catalog", "activation_created", "inbox_pending", "committed_inbox"])
@bounded
async def test_ac_sa_037(project, monkeypatch, boundary):
    """提交前失败或耐久结果未知都不能返回假回执或开始子模型。"""
    from dsh_lua.host.project_store import ProjectStore
    import dsh_lua.host.project_store as storage

    home, workspace = project
    original_insert, original_sync = ProjectStore._insert_event, storage.sync_file
    injected, observed = [], set()
    armed = False

    def insert(self, event):
        result = original_insert(self, event)
        if armed:
            observed.add(event["kind"])
            if not injected and event["kind"] == boundary:
                injected.append(boundary)
                raise sqlite3.OperationalError("消息持久化提交前故障")
        return result

    def sync(descriptor):
        if armed and not injected and boundary == "committed_inbox" and "inbox_pending" in observed:
            injected.append(boundary)
            raise OSError("消息提交后耐久结果未知")
        return original_sync(descriptor)

    monkeypatch.setattr(ProjectStore, "_insert_event", insert)
    monkeypatch.setattr(storage, "sync_file", sync)
    script = Dialogue()
    root, child_id, project_id = None, None, None
    try:
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                    model_transport=script)) as app:
            if boundary in {"inbox_pending", "committed_inbox"}:
                root = await start(app)
                await wait_tree(app, root.session_id)
                child_id = (await relation(app, root))["child_session_id"]
                count = len(script.requests)
                project_id = (await app.invoke("project_info", {}))["project_id"]
                armed = True
                with pytest.raises(ApplicationError) as denied:
                    await send(app, root, message="故障期间不能返回messageId")
                assert denied.value.code.startswith("storage"), denied.value.code
                assert len(script.requests) == count
            else:
                armed = True
                root = await app.start_turn(RunInput(PRIVATE_ROOT))
                result = await root.result()
                assert result["state"] == "failed" and result["code"].startswith("storage"), result
                assert not script.children
    except ApplicationError as issue:
        assert injected and issue.code.startswith("storage"), issue.code
    finally:
        armed = False
    assert injected == [boundary], "必须命中真实存储屏障，禁止无故障通过"
    if child_id is not None:
        persisted = await helpers.history(home, "read_session", {"project_id": project_id, "session_id": child_id})
        accepted = [event for event in selected(persisted["events"], "inbox_pending")
                    if event.get("source", {}).get("kind") == "agent-message"
                    and "故障期间" in event.get("text", "")]
        assert len(accepted) == (1 if boundary == "committed_inbox" else 0)
        recovered = Dialogue()
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                    model_transport=recovered)) as app:
            await app.invoke("resume_session", {"session_id": root.session_id})
            assert recovered.requests == []
            current = await facts(app, child_id)
            for event in accepted:
                assert len([item for item in current if item.get("event_id") == event["event_id"]]) == 1


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--continuable-worker":
    asyncio.run(worker(json.loads(sys.argv[2])))
