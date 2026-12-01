"""安装版消息取消与同树收发验收，不放宽接纳和原始权限契约。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sqlite3
import json

import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.application.turn import TurnDriver
from dsh_lua.host.project_store import ProjectStore
from dsh_lua.host.tool_process import ToolProcesses


_SPEC = spec_from_file_location(
    "continuable_messaging_helpers", Path(__file__).with_name("test_continuable_subagents.py"))
helpers = module_from_spec(_SPEC)
_SPEC.loader.exec_module(helpers)
installed_wheel = helpers.installed_wheel
project = helpers.project
bounded = helpers.bounded

CANCEL_MESSAGE = "发送者取消边界的唯一消息：sender-cancel-033"
SEND_PROMPT = "现在通过模型工具发信并等待接纳回执"


def durable_messages(database, session_id, text):
    """独立连接核对提交，不能把宿主返回值当作持久化证据。"""
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT body FROM events WHERE session_id=? ORDER BY seq", (session_id,)).fetchall()
    events = [json.loads(body) for (body,) in rows]
    return [event for event in events if event["kind"] == "inbox_pending"
            and event.get("source", {}).get("kind") == "agent-message" and event.get("text", "").endswith("\n" + text)]


@pytest.mark.parametrize("boundary", ["before_admission", "after_durable_admission"])
@bounded
async def test_ac_sa_033_model_sender_cancel_preserves_admission(project, monkeypatch, boundary):
    """取消真实发送轮：接纳前零写，提交后保留，忙目标只在安全步骤消费。"""
    home, workspace = project
    blocked, release, sender_closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    model_release, tool_entered, tool_release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    drivers = []
    original_run_tool = TurnDriver._run_tool
    original_handle = ProjectStore.handle
    original_apply = ToolProcesses.apply

    async def run_tool(self, request, timing):
        if request.get("name") != "send_message" or request.get("id") != "cancel-send":
            return await original_run_tool(self, request, timing)
        drivers.append(self)
        try:
            if boundary == "before_admission":
                blocked.set()
                await release.wait()
            return await original_run_tool(self, request, timing)
        finally:
            sender_closed.set()

    async def handle(self, operation, payload):
        result = await original_handle(self, operation, payload)
        is_message = any(event["kind"] == "inbox_pending" and event.get("text", "").endswith("\n" + CANCEL_MESSAGE)
                         for event in payload.get("events", []))
        if boundary == "after_durable_admission" and operation == "append" and is_message:
            blocked.set()
            await release.wait()
        return result

    async def apply(self, operation, arguments):
        if operation == "read_file":
            tool_entered.set()
            await tool_release.wait()
        return await original_apply(self, operation, arguments)

    async def child(request, count, name):
        if count == 1:
            await model_release.wait()
            return helpers.batch(helpers.call("target-read-once", "read_file", name="visible.txt"))
        return "目标已在工具结果之后处理消息"

    async def root(request, count):
        if (SEND_PROMPT in helpers.text(request) and not any(
            message.get("tool_call_id") == "cancel-send" for message in helpers.tool_results(request)
        ) and not any(message.get("source", {}).get("kind") == "subagent" for message in request["messages"])):
            return helpers.batch(helpers.call("cancel-send", "send_message", agent="worker", message=CANCEL_MESSAGE))
        if count == 1:
            return helpers.batch(helpers.spawn())
        return "父收到正常状态通知"

    monkeypatch.setattr(TurnDriver, "_run_tool", run_tool)
    monkeypatch.setattr(ProjectStore, "handle", handle)
    monkeypatch.setattr(ToolProcesses, "apply", apply)
    script = helpers.Dialogue(child=child, root=root)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        initial = await helpers.start(app)
        await helpers.reached(script.entered["worker"])
        linked = await helpers.relation(app, initial)
        child_id = linked["child_session_id"]
        info = await app.invoke("project_info", {})
        database = home / "projects" / info["project_id"] / "state.sqlite3"
        sender = await app.start_turn(RunInput(SEND_PROMPT, session_id=initial.session_id))
        try:
            await helpers.reached(blocked)
            admitted = durable_messages(database, child_id, CANCEL_MESSAGE)
            assert len(admitted) == (boundary == "after_durable_admission")
            assert len(script.children["worker"]) == 1
            assert len(drivers) == 1 and drivers[0].identity["turn_id"] == sender.turn_id
            assert await app.cancel_turn(sender.session_id, sender.turn_id)
            release.set()
            await helpers.reached(sender_closed)
            outcome = await sender.result()
            assert outcome["state"] == "cancelled", outcome
            assert drivers[0].is_interrupted
            assert durable_messages(database, child_id, CANCEL_MESSAGE) == admitted
            assert len(script.children["worker"]) == 1, "取消发送者不能重启或打断忙目标"
            model_release.set()
            await helpers.reached(tool_entered)
            assert len(script.children["worker"]) == 1, "入箱不能打断目标工具交换"
            tool_release.set()
            await helpers.wait_tree(app, initial.session_id)
            requests = script.children["worker"]
            assert len(requests) == 2
            assert (CANCEL_MESSAGE in helpers.text(requests[-1])) == (boundary == "after_durable_admission")
            messages = requests[-1]["messages"]
            call_index = next(index for index, message in enumerate(messages)
                              if any(call["id"] == "target-read-once" for call in message.get("tool_calls", [])))
            assert messages[call_index + 1]["role"] == "tool"
            assert messages[call_index + 1]["tool_call_id"] == "target-read-once"
            assert messages[call_index + 1]["result"]["state"] == "succeeded"
            if admitted:
                index = next(index for index, message in enumerate(messages)
                             if message.get("source", {}).get("message_id") == admitted[0]["source"]["message_id"])
                assert index > call_index + 1, "已接纳消息只能在完整工具结果后投影"
            events = await helpers.facts(app, child_id)
            assert len(helpers.selected(events, "activation_created")) == 1
            assert len(helpers.selected(events, "activation_finished")) == 1
            assert durable_messages(database, child_id, CANCEL_MESSAGE) == admitted
        finally:
            release.set()
            model_release.set()
            tool_release.set()


@bounded
async def test_ac_sa_030_same_tree_siblings_and_lead_omit_duplicate_closing(project):
    """兄弟双向发信保留来源，给lead正文后仅省略重复完成正文。"""
    home, workspace = project
    reader_release, writer_release = asyncio.Event(), asyncio.Event()
    report = "子给父的唯一正文：same-tree-closing-036"
    closing = "不应在完成通知重复出现的正文：closing-036"

    async def child(request, count, name):
        if count == 1:
            await (reader_release if name == "reader" else writer_release).wait()
        results = {message.get("tool_call_id"): message for message in helpers.tool_results(request)}
        if name == "reader" and "reader-to-writer" not in results:
            return helpers.batch(helpers.call("reader-to-writer", "send_message", agent="writer", message="兄弟读者发给写者"))
        if name == "writer" and "writer-to-reader" not in results:
            return helpers.batch(helpers.call("writer-to-reader", "send_message", agent="reader", message="兄弟写者发给读者"))
        if name == "writer" and "writer-to-lead" not in results:
            return helpers.batch(helpers.call("writer-to-lead", "send_message", agent="lead", message=report))
        return closing if name == "writer" else "读者收信完成"

    script = helpers.Dialogue(names=("reader", "writer"), child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await helpers.start(app)
        try:
            await helpers.reached(script.entered["reader"])
            await helpers.reached(script.entered["writer"])
            reader = await helpers.relation(app, root, "create-reader")
            writer = await helpers.relation(app, root, "create-writer")
            reader_release.set()
            writer_release.set()
            await helpers.wait_tree(app, root.session_id)
            expected = [("reader", "reader-to-writer", reader["child_session_id"], writer["child_session_id"], "兄弟读者发给写者"),
                        ("writer", "writer-to-reader", writer["child_session_id"], reader["child_session_id"], "兄弟写者发给读者"),
                        ("writer", "writer-to-lead", writer["child_session_id"], root.session_id, report)]
            for name, call_id, sender, target, text in expected:
                receipts = [message for message in helpers.tool_results(script.children[name][-1])
                            if message.get("tool_call_id") == call_id]
                assert len(receipts) == 1
                result = receipts[0]["result"]
                assert result["state"] == "succeeded", (call_id, result)
                message_id = result["value"]["messageId"]
                pending = [event for event in await helpers.agent_messages(app, target)
                           if event["source"].get("message_id") == message_id]
                assert len(pending) == 1 and pending[0]["text"].endswith("\n" + text)
                assert pending[0]["source"]["sender_session_id"] == sender
            parent_events = await helpers.facts(app, root.session_id)
            notifications = [event for event in helpers.selected(parent_events, "inbox_pending")
                             if event.get("source", {}).get("run_id") == writer["run_id"]
                             and event.get("source", {}).get("kind") != "agent-message"]
            assert len(notifications) == 1, "省略正文不能丢失完成状态通知"
            assert closing not in notifications[0].get("text", "")
            assert report in helpers.text(script.roots[root.session_id][-1])
            assert closing not in helpers.text(script.roots[root.session_id][-1])
            assert len(helpers.selected(await helpers.facts(app, writer["child_session_id"]), "activation_finished")) == 1
        finally:
            reader_release.set()
            writer_release.set()


@bounded
async def test_ac_sa_031_read_only_sibling_wakes_original_write_without_permission_upgrade(project):
    """只读兄弟可以唤醒原写子，但双方权限始终沿创建descriptor。"""
    home, workspace = project
    protected = workspace / "protected-sibling.txt"
    protected.write_text("原始只读数据", encoding="utf-8")
    reader_release = asyncio.Event()

    async def child(request, count, name):
        results = {message.get("tool_call_id"): message for message in helpers.tool_results(request)}
        if name == "reader" and "reader-wake-writer" not in results:
            await reader_release.wait()
            return helpers.batch(helpers.call("reader-wake-writer", "send_message", agent="writer", message="只读兄弟唤醒原写子"))
        if name == "reader" and "reader-write-denied" not in results:
            return helpers.batch(helpers.call("reader-write-denied", "create_file", name="reader-forbidden.txt", text="不得写入"))
        if name == "writer" and "只读兄弟唤醒原写子" in helpers.text(request) and "writer-write-allowed" not in results:
            return helpers.batch(helpers.call("writer-write-allowed", "create_file", name="writer-allowed.txt", text="原写权限保留"))
        return "权限边界已核验：" + name

    script = helpers.Dialogue(names=("writer", "reader"), child=child)
    source = """
local catalog = require('profiles.backend')
local original = catalog.plugins.subagent
catalog.plugins['selective-subagent'] = { inject = original.inject, setup = function(ctx)
    local config = {}
    original.setup(ctx, config)
    local service = ctx:get('subagent')
    local start = service.start
    function service:start(provider, turn, call)
        config.permission_mode = call.arguments.name == 'reader' and 'read-only' or 'workspace-write'
        return start(self, provider, turn, call)
    end
end }
return catalog
"""
    spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=script,
                           permission_mode="workspace-write", catalog_source=source,
                           caller_overlay=[{"op": "replace", "id": "subagent", "plugin": "selective-subagent"}])
    async with open_application(spec) as app:
        root = await helpers.start(app)
        writer = await helpers.relation(app, root, "create-writer")
        reader = await helpers.relation(app, root, "create-reader")
        try:
            reader_release.set()
            await helpers.wait_tree(app, root.session_id)
            reader_results = {message.get("tool_call_id"): message["result"]
                              for message in helpers.tool_results(script.children["reader"][-1])}
            assert reader_results["reader-wake-writer"]["state"] == "succeeded", reader_results
            assert reader_results["reader-write-denied"]["state"] != "succeeded", reader_results
            writer_results = {message.get("tool_call_id"): message["result"]
                              for message in helpers.tool_results(script.children["writer"][-1])}
            assert writer_results["writer-write-allowed"]["state"] == "succeeded", writer_results
            assert not (workspace / "reader-forbidden.txt").exists()
            assert (workspace / "writer-allowed.txt").read_text(encoding="utf-8") == "原写权限保留"
            assert protected.read_text(encoding="utf-8") == "原始只读数据"
            for link, mode in [(writer, "workspace-write"), (reader, "read-only")]:
                descriptors = helpers.selected(await helpers.facts(app, link["child_session_id"]), "subagent/descriptor")
                assert len(descriptors) == 1 and descriptors[0]["permission_mode"] == mode
        finally:
            reader_release.set()
