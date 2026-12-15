"""非全屏输入链的业务验收；真实终端模式、回滚和鼠标不由本文件证明。"""

import asyncio
import json
from pathlib import Path
import sys

import pytest
from rich.cells import cell_len

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.application import Application
from dsh_lua.channels.tui.commands import COMMANDS
from dsh_lua.channels.tui.controller import TuiController
from dsh_lua.channels.tui.statusline import build_statusline
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_SUPPORT = spec_from_file_location("business_support", Path(__file__).parents[1] / "tui_support.py")
support = module_from_spec(_SUPPORT)
_SUPPORT.loader.exec_module(support)
(approval_case, approvals_case, batch, bounded, call, child_case, draft, installed,
 interface, jobs_case, plain, press, printed, question_case, reached, saved, send,
 tool_case, usage_case, usage_response) = (getattr(support, name) for name in (
    "approval_case", "approvals_case", "batch", "bounded", "call", "child_case", "draft", "installed",
    "interface", "jobs_case", "plain", "press", "printed", "question_case", "reached", "saved", "send",
    "tool_case", "usage_case", "usage_response"))


@bounded
async def test_ac_ui_001(tmp_path):
    project, root, _ = await saved(tmp_path)
    async with interface(tmp_path, profile="history", project_id=project, session_id=root) as (app, pipe, controller):
        await reached(lambda: "根会话已保存正文" in printed(app))
        assert "原始用户输入" in printed(app)
        assert not await controller.submit("只读上下文不得执行")


@bounded
async def test_ac_ui_002(tmp_path):
    release = asyncio.Event()

    async def model(request):
        yield "首段预览"
        await release.wait()
        yield "及最终正文"

    async with interface(tmp_path, model) as (app, pipe, controller):
        try:
            await send(app, "预览测试")
            await reached(lambda: bool(controller.state.previews))
            assert "首段预览" in plain(app.panel_text(100, 30))
            assert "首段预览" not in printed(app)
            assert controller.state.turn_state == "running"
            release.set()
            await reached(lambda: controller.state.turn_state == "succeeded")
            await reached(lambda: "首段预览及最终正文" in printed(app))
            assert printed(app).count("首段预览及最终正文") == 1
            assert not controller.state.previews
        finally:
            release.set()


@bounded
async def test_ac_ui_003(tmp_path, monkeypatch):
    from dsh_lua.host.tool_process import ToolProcesses
    original = ToolProcesses._exchange
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(self, process, request, operation):
        if request["id"] == "root-read":
            entered.set()
            await release.wait()
        return await original(self, process, request, operation)

    monkeypatch.setattr(ToolProcesses, "_exchange", held)
    async with child_case(tmp_path) as (app, pipe, controller, child_release):
        try:
            await entered.wait()
            await reached(lambda: len(controller.state.agents) == 2 and bool(controller.state.tools))
            assert any(key[2] == "root-read" and value["state"] == "running" for key, value in controller.state.tools.items())
            assert any(agent.get("name") == "worker" and agent["state"] == "running" for agent in controller.state.agents.values())
            panel = plain(app.panel_text(100, 30))
            assert "工具" in panel and ("worker" in panel or "子代理" in panel)
        finally:
            release.set()


@bounded
async def test_ac_ui_004(tmp_path):
    entered = asyncio.Event()

    async def model(request):
        entered.set()
        await asyncio.Event().wait()
        yield "不应出现"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "取消指定轮")
        await entered.wait()
        await press(pipe, "\x03")
        await reached(lambda: controller.state.turn_state == "cancelled")
        assert controller.state.mode != "closed"
        await reached(lambda: "取消" in printed(app) + plain(app.hint_text()))


@bounded
async def test_ac_ui_005(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        assert app.pop.choices[app.pop.selected].id == "deny"
        await press(pipe, "\r")
        await reached(lambda: controller.state.turn_state == "succeeded")
        resolved = [event for event in controller.state.events if event["kind"] == "approval_resolved"]
        assert resolved[-1]["request_id"] == request_id and resolved[-1]["decision"] == "deny"
        assert outcomes[-1]["result"] == {"state": "failed", "code": "permission_denied"}


@bounded
async def test_ac_ui_007(tmp_path):
    requests = []

    async def model(request):
        requests.append(request["messages"][-1]["text"])
        yield "已接收"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await press(pipe, "中文\x0aa\x1b[Db\r")
        await reached(lambda: bool(requests))
        assert requests == ["中文\nba"]


@bounded
async def test_ac_ui_008(tmp_path):
    requests = []

    async def model(request):
        requests.append(request)
        yield "完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await press(pipe, "\x1b[200~第一行\r\n第二行\x1b[201~")
        assert app.band.buffer.text == "第一行\n第二行" and requests == []
        await press(pipe, "\r")
        await reached(lambda: bool(requests))
        assert requests[0]["messages"][-1]["text"] == "第一行\n第二行"


@bounded
async def test_ac_ui_010(tmp_path, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    requests = []
    original = Application.start_turn

    async def held(self, request):
        entered.set()
        await release.wait()
        return await original(self, request)

    async def model(request):
        requests.append(request)
        yield "完成"

    monkeypatch.setattr(Application, "start_turn", held)
    async with interface(tmp_path, model) as (app, pipe, controller):
        try:
            draft(app, "只发送一次")
            app.submit()
            await entered.wait()
            app.submit()
            release.set()
            await reached(lambda: controller.state.turn_state == "succeeded")
            assert len(requests) == 1
            assert len([event for event in controller.state.events if event["kind"] == "accepted"]) == 1
        finally:
            release.set()


@bounded
async def test_ac_ui_011(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()

    async def model(request):
        entered.set()
        await release.wait()
        yield "完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        try:
            await send(app, "占用轮次")
            await entered.wait()
            await send(app, "保留新草稿")
            assert "session_busy" in controller.state.notice
            assert app.band.buffer.text == "保留新草稿"
        finally:
            release.set()


@bounded
async def test_ac_ui_012(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        await press(pipe, "\x1b[B\r")
        await reached(lambda: controller.state.turn_state == "succeeded")
        assert outcomes[-1]["result"]["value"]["text"] == "审批后的正文"
        assert any(event["kind"] == "approval_resolved" and event["request_id"] == request_id
                   and event["decision"] == "allow" for event in controller.state.events)


@bounded
async def test_ac_ui_013(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        app.cancel_turn()
        await reached(lambda: controller.state.turn_state == "cancelled")
        assert not await controller.respond(request_id, "allow")
        assert not any(event["kind"] == "tool_started" for event in controller.state.events)


@bounded
async def test_ac_ui_014(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        await reached(lambda: "父首轮正文" in printed(app))
        first = controller.state.events[0]["turn_id"]
        release.set()
        await reached(lambda: "父后续正文" in printed(app))
        assert any(event["kind"] == "accepted" and event["turn_id"] != first
                   and event["session_id"] == controller.state.session_id for event in controller.state.events)


@bounded
async def test_ac_ui_015(tmp_path):
    async with jobs_case(tmp_path) as (app, pipe, controller):
        await reached(lambda: controller.state.turn_state == "succeeded")
        assert any(job["status"] == "running" for job in controller.state.jobs.values())
        assert "后台" in controller.state.work_status()
        await reached(lambda: not controller.state.current_turns and all(
            not agent.get("depth") or agent["state"] not in {"queued", "running", "stopping", "scheduled", "pending"}
            for agent in controller.state.agents.values()))
        assert plain(app.panel_text(100, 30)) == ""
        assert "任务" in plain(app.status_text(240))
        listing = await controller.open_popup("tasks")
        assert {item.id for item in listing.items} == {job_id for owner, job_id in controller.state.jobs}


@pytest.mark.parametrize("status", ["queued", "running", "stopping"])
@bounded
async def test_ac_ui_134(tmp_path, status):
    async with interface(tmp_path) as (app, pipe, controller):
        controller.state.jobs[("owner", "background-service")] = {"status": status, "label": "后台服务独有标记"}
        assert plain(app.panel_text(100, 30)) == ""
        assert "任务1" in plain(app.status_text(240))


@bounded
async def test_ac_ui_135(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        state = controller.state
        state.select("root")
        state.current_turns["root"] = "turn"
        state.turn_state = "running"
        state.tools[("root", "turn", "call")] = {"name": "前台工具", "state": "running"}
        state.agents["child"] = {"session_id": "child", "depth": 1, "name": "工作代理", "state": "running"}
        state.jobs[("root", "background-service")] = {"status": "running", "label": "后台服务独有标记"}
        panel = plain(app.panel_text(100, 30))
        assert "正在处理" in panel and "前台工具" in panel and "工作代理" in panel
        assert "后台服务独有标记" not in panel and "后台" not in panel
        assert "任务1" in plain(app.status_text(240))


@bounded
async def test_ac_ui_016(tmp_path):
    entered = asyncio.Event()

    async def model(request):
        entered.set()
        await asyncio.Event().wait()
        yield "不会提交"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "退出前的执行")
        await entered.wait()
        backend = controller.app
        await send(app, "/quit")
        assert app.pop is None
        await reached(lambda: controller.state.mode == "closed")
    with pytest.raises(ApplicationError, match="application_closed"):
        await backend.start_turn(RunInput("禁止新执行"))


@bounded
async def test_ac_ui_017(tmp_path, monkeypatch):
    from dsh_lua.host.shell_process import ShellProcesses

    async def fail(self):
        raise ApplicationError("shell_cleanup_failed")

    async with interface(tmp_path) as (app, pipe, controller):
        monkeypatch.setattr(ShellProcesses, "aclose", fail)
        await send(app, "/quit")
        await reached(lambda: controller.state.mode == "closed")
        assert controller.status_code == 1
        assert "释放" in controller.state.notice


@bounded
async def test_ac_ui_019(tmp_path):
    async def model(request):
        yield "安全\x1b[2J\x1b]52;c;secret\x07[red]正文"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "不可信输出")
        await reached(lambda: controller.state.turn_state == "succeeded")
        await reached(lambda: "安全[red]正文" in printed(app))
        assert "\x1b" not in printed(app)
        assert any("\x1b" in event.get("text", "") for event in controller.state.events)


@bounded
async def test_ac_ui_020(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    requests = []

    async def model(request):
        requests.append(request)
        entered.set()
        await release.wait()
        yield "未闭合后的正文"

    async with open_application(ApplicationSpec(project_home=tmp_path / "home", model_transport=model)) as writer:
        turn = await writer.start_turn(RunInput("仍在执行"))
        await entered.wait()
        project = (await writer.invoke("project_info", {}))["project_id"]
        payload = {"project_id": project, "session_id": turn.session_id}
        before = await writer.invoke("read_session", payload)
        try:
            async with interface(tmp_path, profile="history", project_id=project, session_id=turn.session_id) as (app, pipe, controller):
                await send(app, "不得执行")
                assert controller.state.is_history and len(requests) == 1
                assert not any(event["kind"] == "terminal" for event in controller.state.events)
                assert await writer.invoke("read_session", payload) == before
        finally:
            release.set()
        await turn.result()


@bounded
async def test_ac_ui_022(tmp_path):
    project, root, _ = await saved(tmp_path, turns=60)
    async with interface(tmp_path, profile="history", project_id=project, session_id=root) as (app, pipe, controller):
        assert len(controller.state.events) == 100
        cursor = controller.state.history_cursor
        await controller.next_page()
        assert controller.state.history_cursor > cursor
        for _ in range(10):
            await controller.next_page()
        identities = [(event["session_id"], event["seq"]) for event in controller.state.events]
        assert len(identities) == len(set(identities)) <= 500
        await app.printer.drain()
        before = list(app.printed)
        await controller.next_page()
        await app.printer.drain()
        assert list(app.printed) == before


@bounded
async def test_ac_ui_023(tmp_path):
    project, root, _ = await saved(tmp_path)
    requests = []

    async def model(request):
        requests.append(request)
        yield "续聊正文"

    async with interface(tmp_path, model, project_id=project) as (app, pipe, controller):
        await controller.select(root)
        await send(app, "继续原会话")
        await reached(lambda: "续聊正文" in printed(app))
        assert controller.state.session_id == root
        assert any(message.get("text") == "根会话已保存正文" for message in requests[-1]["messages"])


@bounded
async def test_ac_ui_024(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        root = controller.state.session_id
        await send(app, "/new")
        await send(app, "另一棵树")
        await reached(lambda: controller.state.session_id not in {None, root})
        other = controller.state.session_id
        release.set()
        await reached(lambda: all(task.done() for task in controller._observers.values()))
        assert all(event["root_session_id"] == other for event in controller.state.events)
        await controller.select(root)
        assert any(event["root_session_id"] == root for event in controller.state.events)


@bounded
async def test_ac_ui_025(tmp_path):
    entered = asyncio.Queue()

    async def model(request):
        await entered.put(request)
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "根A")
        await entered.get()
        root_a = controller.state.session_id
        await send(app, "/new")
        await send(app, "根B")
        await entered.get()
        root_b = controller.state.session_id
        await controller.select(root_a)
        await press(pipe, "\x03")
        await reached(lambda: controller.state.turn_state == "cancelled")
        assert not controller._observers[root_b].done()
        agents = (await controller.app.invoke("list_agents", {"session_id": root_b}))["agents"]
        assert agents[0]["state"] == "running"


@bounded
async def test_ac_ui_027(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        await reached(lambda: len(controller.state.agents) == 2)
        child = next(agent["session_id"] for agent in controller.state.agents.values() if agent.get("depth", 0))
        await controller.select(child)
        before = list(controller.state.events)
        await send(app, "不能作为根续聊")
        assert controller.is_read_only and controller.state.events == before
        assert app.band.buffer.text == "不能作为根续聊"


@bounded
async def test_ac_ui_029(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        await press(pipe, "\x1b")
        assert app.pop is None and await controller.approval(request_id) is not None
        await send(app, "/ask " + request_id)
        assert app.pop.data.kind == "approval" and outcomes == []
        assert app.pop.data.details["request_id"] == request_id
        await press(pipe, "\r")
        await reached(lambda: controller.state.turn_state == "succeeded")


@bounded
async def test_ac_ui_031(tmp_path):
    requests = []

    async def model(request):
        requests.append(request["messages"][-1]["text"])
        yield "文本已接收"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await press(pipe, "/help\r")
        await reached(lambda: app.pop is not None)
        assert app.pop.data.kind == "help" and requests == []
        await press(pipe, "\x1b")
        await press(pipe, "普通文本\r")
        await reached(lambda: bool(requests))
        assert requests == ["普通文本"]


@bounded
async def test_ac_ui_032(tmp_path):
    requests = []

    async def model(request):
        requests.append(request)
        yield "不应出现"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "/unknown")
        assert app.band.buffer.text == "/unknown"
        assert "未知命令" in controller.state.notice and requests == []


@pytest.mark.parametrize("text", ["/help extra", "/stop extra", "/new extra", "/quit extra", "/history --bad", "/tasks one two", "/agents\nchild"])
@bounded
async def test_ac_ui_033(tmp_path, text):
    requests = []

    async def model(request):
        requests.append(request)
        yield "不应出现"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, text)
        assert app.band.buffer.text == text
        assert requests == [] and controller.state.session_id is None
        assert controller.state.notice


@bounded
async def test_ac_ui_034(tmp_path):
    requests = []

    async def model(request):
        requests.append(request["messages"][-1]["text"])
        yield "转义原文已接收"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await press(pipe, "//help\r")
        await reached(lambda: bool(requests))
        assert requests == ["/help"]


@bounded
async def test_ac_ui_035(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        for prefix, expected in (("/hs", {"/history"}), ("/a", {"/tasks", "/agents", "/ask"}),
                                 ("/", {command.name for command in COMMANDS})):
            draft(app, prefix)
            await asyncio.sleep(0.05)
            candidates = controller.command_candidates(prefix)
            assert {item.name for item in candidates} == expected
            assert all(item.description and item.availability for item in candidates)
            panel = plain(app.panel_text(100, 30))
            assert "命令" in panel
            rows = [line for line in panel.splitlines() if line.startswith(("› /", "  /"))]
            assert len(rows) <= 8
            if prefix == "/":
                assert len(candidates) == 10 and len(rows) == 8
        assert len(COMMANDS) == 10


@bounded
async def test_ac_ui_036(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await press(pipe, "/hist\t")
        await reached(lambda: app.band.buffer.text == "/history")
        assert controller.state.session_id is None and controller.state.events == []
        assert app.pop is None


@bounded
async def test_ac_ui_037(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await press(pipe, "/hel\r")
        assert app.band.buffer.text == "/help" and app.pop is None
        assert controller.state.session_id is None
        await press(pipe, "\r")
        await reached(lambda: app.pop is not None)
        assert app.pop.data.kind == "help"
        assert controller.state.session_id is None


@bounded
async def test_ac_ui_038(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await press(pipe, "/zzzz\r")
        assert controller.command_candidates("/zzzz") == []
        assert app.band.buffer.text == "/zzzz"
        assert "未知命令" in controller.state.notice


@bounded
async def test_ac_ui_039(tmp_path):
    await saved(tmp_path)
    async with interface(tmp_path) as (app, pipe, controller):
        draft(app, "草稿中文\n保留第二行", 2)
        await app.open_popup("history")
        draft(app, "列表筛选", 1)
        await press(pipe, "\r")
        await reached(lambda: app.pop is not None and app.pop.data.kind == "history_detail")
        back = next(index for index, item in enumerate(app.pop.choices) if item.id == "back")
        await press(pipe, "\x1b[B" * back + "\r")
        await reached(lambda: app.pop is not None and app.pop.data.kind == "history")
        assert app.band.buffer.text == "列表筛选" and app.band.buffer.cursor_position == 1
        await press(pipe, "\x1b")
        assert app.band.buffer.text == "草稿中文\n保留第二行"
        assert app.band.buffer.cursor_position == 2


@bounded
async def test_ac_ui_041(tmp_path):
    entered = asyncio.Event()

    async def model(request):
        if not any(item.get("role") == "tool" for item in request["messages"]):
            yield batch(call("bash", "background", command="sleep 30", background=True))
            return
        entered.set()
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model, permission_mode="danger-full-access") as (app, pipe, controller):
        await send(app, "保持活轮与任务")
        await entered.wait()
        await reached(lambda: bool(controller.state.jobs))
        session = controller.state.session_id
        turn = controller.state.current_turns[session]
        owner, job_id = next(iter(controller.state.jobs))
        await app.open_popup("tasks")
        await press(pipe, "\x1b")
        observed = await controller.app.invoke("job_observe", {"session_id": owner, "job_id": job_id})
        assert observed["status"] == "running"
        assert controller.state.current_turns[session] == turn
        assert controller.state.turn_state == "running"
        assert not any(event["kind"] in {"approval_resolved", "question_resolved"} for event in controller.state.events)


@bounded
async def test_ac_ui_042(tmp_path, monkeypatch):
    async with interface(tmp_path) as (app, pipe, controller):
        entered, release = asyncio.Event(), asyncio.Event()
        original = controller.open_popup

        async def held(kind, target=None):
            if kind == "tasks":
                entered.set()
                await release.wait()
            return await original(kind, target)

        monkeypatch.setattr(controller, "open_popup", held)
        old = asyncio.create_task(app.open_popup("tasks"))
        await entered.wait()
        await app.open_popup("help")
        release.set()
        await old
        assert app.pop.data.kind == "help"


@bounded
async def test_ac_ui_043(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "read.txt").write_text("待审批", encoding="utf-8")

    async def model(request):
        entered.set()
        await release.wait()
        yield batch(call("read_file", "read", name="read.txt"))

    async with interface(tmp_path, model, caller_overlay=support.policy()) as (app, pipe, controller):
        try:
            await send(app, "先运行再询问")
            await entered.wait()
            draft(app, "主草稿", 1)
            await app.open_popup("help")
            await press(pipe, "\x1b[B" * 3)
            draft(app, "筛选草稿", 2)
            release.set()
            await reached(lambda: app.pop is not None and app.pop.data.kind == "approval")
            request_id = next(iter(controller.state.approvals))
            await press(pipe, "\x1b")
            assert app.pop.data.kind == "help" and app.pop.selected == 3
            assert app.band.buffer.text == "筛选草稿" and app.band.buffer.cursor_position == 2
            assert await controller.approval(request_id) is not None
        finally:
            release.set()


@bounded
async def test_ac_ui_044(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        await reached(lambda: len(controller.state.agents) == 2)
        root = controller.state.session_id
        child = next(agent["session_id"] for agent in controller.state.agents.values() if agent.get("depth", 0))
        await controller.select(child)
        assert child[:8] in plain(app.status_text(180))
        assert "只读" in plain(app.hint_text())
        await controller.select(root)
        assert root[:8] in plain(app.status_text(180)) and not controller.state.is_child


@bounded
async def test_ac_ui_045(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        assert app.hint_text() == ""
        draft(app, "/")
        await reached(lambda: app.hint_text() == "")
        await app.open_popup("help")
        assert app.hint_text() == ""
        app.close_popup()
        await send(app, "/unknown")
        assert "未知" in plain(app.hint_text())


@bounded
async def test_ac_ui_046(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        await press(pipe, "\x1b")
        assert "/ask" in plain(app.hint_text())
        await send(app, "/ask " + request_id)
        assert app.pop.data.details["request_id"] == request_id
        assert not any(event["kind"] == "approval_resolved" for event in controller.state.events)


@bounded
async def test_ac_ui_047(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        text = plain(app.status_text(180)) + plain(app.panel_text(100, 30))
        assert "0%" not in text and "200k" not in text
        assert "step" not in text and "$0" not in text
        assert "—" in text or "不可用" in text


@bounded
async def test_ac_ui_048(tmp_path):
    async with jobs_case(tmp_path) as (app, pipe, controller):
        await send(app, "/tasks")
        expected = set()
        agents = (await controller.app.invoke("list_agents", {"session_id": controller.state.root_session_id}))["agents"]
        for agent in agents:
            jobs = (await controller.app.invoke("job_list", {"session_id": agent["session_id"]}))["jobs"]
            for job in jobs:
                expected.add(job["job_id"])
                assert agent["session_id"] in next(item.detail for item in app.pop.data.items if item.id == job["job_id"])
        assert {item.id for item in app.pop.data.items} == expected and len(expected) == 2


@bounded
async def test_ac_ui_049(tmp_path):
    async with jobs_case(tmp_path) as (app, pipe, controller):
        await send(app, "/tasks")
        root = controller.state.root_session_id
        jobs = (await controller.app.invoke("job_list", {"session_id": root}))["jobs"]
        selected = jobs[0]["job_id"]
        async with asyncio.timeout(12):
            while True:
                page = await controller.app.invoke("job_observe", {"session_id": root, "job_id": selected})
                if "root-output" in page["stdout"]["text"]:
                    break
                await asyncio.sleep(0.02)
        await app.open_popup("tasks", selected)
        assert "root-output" in str(app.pop.data.details)
        await press(pipe, "\r")
        assert "root-output" in str(app.pop.data.details)
        output = await controller.app.invoke("job_output", {"session_id": root, "job_id": selected})
        assert output["stdout"]["text"] == "root-output"
        assert isinstance(output["stdout"]["is_truncated"], bool)


@bounded
async def test_ac_ui_050(tmp_path):
    async with jobs_case(tmp_path) as (app, pipe, controller):
        await send(app, "/tasks")
        selected, other = app.pop.data.items
        await app.open_popup("tasks", selected.id)
        stop = next(index for index, item in enumerate(app.pop.choices) if item.id == "stop")
        await press(pipe, "\x1b[B" * stop + "\r")
        await reached(lambda: app.pop is not None and app.pop.data.kind == "task_stop_confirm")
        target = app.pop.data.target
        assert "所有者" in str(app.pop.data.details) and selected.id in str(app.pop.data.details)
        await press(pipe, "\r")
        async with asyncio.timeout(12):
            while True:
                popup = (await controller.execute_command("/tasks")).payload
                if "killed" in next(item.label for item in popup.items if item.id == selected.id):
                    break
                await asyncio.sleep(0.02)
        assert "running" in next(item.label for item in popup.items if item.id == other.id)
        assert (await controller.perform_popup("confirm", target)).kind == "error"


@bounded
async def test_ac_ui_051(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        await send(app, "/agents")
        agents = (await controller.app.invoke("list_agents", {"session_id": controller.state.root_session_id}))["agents"]
        assert {item.id for item in app.pop.data.items} == {agent["session_id"] for agent in agents}
        for agent in agents:
            assert agent["state"] in next(item.label for item in app.pop.data.items if item.id == agent["session_id"])


@bounded
async def test_ac_ui_052(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        root = controller.state.session_id
        before = await controller.sessions()
        await send(app, "/agents worker")
        assert app.pop.data.kind == "agent_detail" and controller.state.session_id == root
        assert "worker" in str(app.pop.data.details) and "session_id" in str(app.pop.data.details)
        await press(pipe, "\r")
        await reached(lambda: app.pop is not None and app.pop.data.kind == "agents")
        assert controller.state.session_id == root and await controller.sessions() == before
        assert not release.is_set()


@bounded
async def test_ac_ui_053(tmp_path):
    gates = {}

    async def model(request):
        first = request["messages"][0]
        if first.get("source", {}).get("kind") == "agent-message":
            await gates.setdefault(first["text"], asyncio.Event()).wait()
            yield "子完成"
        elif any(item.get("role") == "tool" for item in request["messages"]):
            yield "根完成"
        else:
            yield batch(call("subagent", "dispatch", name="worker", description="同名Agent", prompt=first["text"]))

    async with interface(tmp_path, model) as (app, pipe, controller):
        try:
            await send(app, "树一")
            await reached(lambda: len(controller.state.agents) == 2)
            first = controller.state.session_id
            child = next(agent["session_id"] for agent in controller.state.agents.values() if agent.get("depth"))
            await send(app, "/new")
            await send(app, "树二")
            await reached(lambda: len(controller.state.agents) == 2)
            second = controller.state.session_id
            rejected = "/agents " + child
            await send(app, rejected)
            assert app.band.buffer.text == rejected and app.pop is None
            await send(app, "/agents worker")
            assert second in str(app.pop.data.details) and first not in str(app.pop.data.details)
            assert controller.state.session_id == second
        finally:
            for gate in gates.values():
                gate.set()


@bounded
async def test_ac_ui_054(tmp_path):
    async with approvals_case(tmp_path) as (app, pipe, controller):
        await app.open_popup("ask")
        assert app.pop.data.kind == "ask"
        assert {item.id for item in app.pop.data.items} == set(controller._pending_approvals)
        assert len(app.pop.data.items) == 2 and len(controller.state.approvals) == 1
        for item in app.pop.data.items:
            request = await controller.approval(item.id)
            assert request["session_id"] in item.detail and request["turn_id"] in item.detail
        assert any(item.label.startswith("工具确认") for item in app.pop.data.items)
        assert app.pop.data.details["lines"] == ()


@bounded
async def test_ac_ui_055(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        await press(pipe, "\x1b")
        await send(app, "/ask " + request_id)
        first = app.pop.data
        await press(pipe, "\x1b")
        await send(app, "/ask " + request_id)
        assert first.details["request_id"] == app.pop.data.details["request_id"] == request_id
        assert (await controller.approval(request_id))["state"] == "pending"
        assert app.pop.choices[0].id == "deny" and outcomes == []


@bounded
async def test_ac_ui_056(tmp_path):
    async with approval_case(tmp_path) as (app, pipe, controller, request_id, outcomes):
        target = app.pop.data.target
        app.cancel_turn()
        await reached(lambda: controller.state.turn_state == "cancelled")
        assert (await controller.execute_command("/ask " + request_id)).kind == "error"
        assert (await controller.perform_popup("allow", target)).kind == "error"
        assert not any(event["kind"] == "tool_started" for event in controller.state.events)


@bounded
async def test_ac_ui_057(tmp_path):
    project, root, headers = await saved(tmp_path, child=True)
    async with interface(tmp_path, project_id=project) as (app, pipe, controller):
        await send(app, "/history")
        assert {item.id for item in app.pop.data.items} == {header["session_id"] for header in headers}
        assert root in {item.id for item in app.pop.data.items}
        assert controller.state.session_id is None


@bounded
async def test_ac_ui_058(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    requests = []

    async def model(request):
        requests.append(request)
        entered.set()
        await release.wait()
        yield "尚未提交"

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    writer = TuiController(ApplicationSpec(workspace=workspace, project_home=tmp_path / "home", model_transport=model))
    await writer.open()
    try:
        await writer.submit("未闭合输入")
        await entered.wait()
        root = writer.state.session_id
        async with interface(tmp_path, profile="history", project_id=writer.project_id) as (app, pipe, reader):
            payload = {"project_id": reader.project_id, "session_id": root}
            before = await reader.app.invoke("read_session", payload)
            await send(app, "/history " + root)
            assert "未闭合输入" in str(app.pop.data.details) and reader.state.session_id is None
            await press(pipe, "\x1b")
            assert reader.state.session_id is None
            assert await reader.app.invoke("read_session", payload) == before and len(requests) == 1
    finally:
        release.set()
        await writer.close()


@bounded
async def test_ac_ui_059(tmp_path):
    project, root, _ = await saved(tmp_path)
    requests = []

    async def model(request):
        requests.append(request)
        yield "续聊结果"

    async with interface(tmp_path, model, project_id=project) as (app, pipe, controller):
        await send(app, "/history " + root)
        assert controller.state.session_id is None and requests == []
        await press(pipe, "\r")
        await reached(lambda: controller.state.session_id == root)
        assert controller.is_read_only and requests == []
        await send(app, "/history " + root)
        await press(pipe, "\x1b[B\r")
        await reached(lambda: not controller.is_read_only and app.pop is None)
        assert requests == []
        await send(app, "接着说")
        await reached(lambda: "续聊结果" in printed(app))
        assert "根会话已保存正文" in str(requests[0]["messages"])


@bounded
async def test_ac_ui_060(tmp_path):
    project, root, _ = await saved(tmp_path, turns=60)
    async with interface(tmp_path, profile="history", project_id=project) as (app, pipe, controller):
        await send(app, "/history --next")
        assert "history_preview_required" in controller.state.notice
        await send(app, "/history " + root)
        projection = controller._popups._history[root]
        cursor = projection.history_cursor
        await send(app, "/history --next")
        assert projection.history_cursor > cursor
        for _ in range(8):
            await send(app, "/history --next")
        identities = [(event["session_id"], event["seq"]) for event in projection.events]
        assert len(identities) == len(set(identities)) <= 500
        before = projection.history_cursor, len(projection.events)
        await send(app, "/history --next")
        assert (projection.history_cursor, len(projection.events)) == before
        assert controller.state.events == [] and controller.state.session_id is None


@bounded
async def test_ac_ui_061(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await send(app, "/help")
        popup = app.pop.data
        assert {item.id for item in popup.items} == {item.name for item in controller.command_candidates("/")}
        assert len(popup.items) == 9 and all(item.detail for item in popup.items)
        for item in popup.items:
            if item.id not in {"/new", "/stop", "/quit"}:
                assert (await controller.execute_command(item.id)).kind == "popup"


@bounded
async def test_ac_ui_062(tmp_path):
    project, root, _ = await saved(tmp_path)
    async with interface(tmp_path, profile="history", project_id=project) as (app, pipe, controller):
        assert controller.state.is_history and controller.spec.model_transport is None
        payload = {"project_id": project, "session_id": root}
        before = await controller.app.invoke("read_session", payload)
        await send(app, "/help")
        candidates = {item.name: item for item in controller.command_candidates("/")}
        for name in ("/new", "/stop", "/resume"):
            availability = candidates[name].availability
            assert availability != "可用"
            assert availability in next(item.detail for item in app.pop.data.items if item.id == name)
            assert (await controller.execute_command(name)).kind == "error"
        assert controller.state.session_id is None
        assert await controller.app.invoke("read_session", payload) == before


@bounded
async def test_ac_ui_063(tmp_path):
    entered = asyncio.Event()

    async def model(request):
        entered.set()
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "原根")
        await entered.wait()
        root = controller.state.session_id
        draft(app, "保留草稿")
        await asyncio.sleep(0)
        await app.execute("/new")
        assert controller._drafts[root] == "保留草稿" and controller.state.session_id is None
        agents = (await controller.app.invoke("list_agents", {"session_id": root}))["agents"]
        assert agents[0]["state"] == "running"


@bounded
async def test_ac_ui_064(tmp_path, monkeypatch):
    entered = asyncio.Queue()

    async def model(request):
        await entered.put(request)
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "根一")
        await entered.get()
        first = controller.state.session_id
        await send(app, "/new")
        await send(app, "根二")
        await entered.get()
        second = controller.state.session_id
        await controller.select(first)
        original = controller.app.cancel_turn
        gate, release = asyncio.Event(), asyncio.Event()

        async def held(session, turn):
            gate.set()
            await release.wait()
            return await original(session, turn)

        monkeypatch.setattr(controller.app, "cancel_turn", held)
        stopping = asyncio.create_task(app.execute("/stop"))
        await gate.wait()
        await controller.select(second)
        release.set()
        await stopping
        agents = (await controller.app.invoke("list_agents", {"session_id": second}))["agents"]
        assert agents[0]["state"] == "running"
        await reached(lambda: any(event["kind"] == "terminal" and event.get("state") == "cancelled"
                                 for event in controller._latest_frames[first].values()))


def choice_question(*, multiple=False):
    return {"id": "destination", "prompt": "选择交付目标", "multiple": multiple, "options": [
        {"id": "local", "label": "本地"}, {"id": "remote", "label": "远端"}, {"id": "archive", "label": "归档"}]}


async def assert_answer(controller, requested, outcomes, expected):
    await reached(lambda: controller.state.turn_state == "succeeded" and bool(outcomes))
    assert outcomes[-1]["result"] == {"state": "succeeded", "value": {
        "request_id": requested["request_id"], "answers": expected}}
    resolved = [event for event in controller.state.events if event["kind"] == "question_resolved"]
    assert len(resolved) == 1 and resolved[0]["state"] == "answered"
    for key in ("request_id", "session_id", "turn_id", "call_id"):
        assert resolved[0][key] == requested[key]
    assert resolved[0]["answers"] == expected
    assert await controller.app.invoke("get_question", {"request_id": requested["request_id"]}) is None
    assert not any(event["kind"].startswith("approval_") for event in controller.state.events)


@bounded
async def test_ac_ui_070(tmp_path):
    async with question_case(tmp_path, choice_question()) as (app, pipe, controller, request, outcomes, calls):
        await press(pipe, "\x1b[B\r")
        await assert_answer(controller, request, outcomes, {"destination": "remote"})
        assert len(calls) == 2


@bounded
async def test_ac_ui_071(tmp_path):
    async with question_case(tmp_path, choice_question(multiple=True)) as (app, pipe, controller, request, outcomes, calls):
        with pytest.raises(ApplicationError, match="invalid_question_answers"):
            await controller.app.invoke("respond_question", {"request_id": request["request_id"],
                                                             "answers": {"destination": ["local", "local"]}})
        assert await controller.app.invoke("get_question", {"request_id": request["request_id"]}) is not None
        await press(pipe, " \x1b[B\x1b[B ")
        assert app.pop.checked == {"local", "archive"}
        await press(pipe, "\r")
        await assert_answer(controller, request, outcomes, {"destination": ["local", "archive"]})


@bounded
async def test_ac_ui_072(tmp_path):
    async with question_case(tmp_path, {"id": "notes", "prompt": "填写中文补充说明"}) as case:
        app, pipe, controller, request, outcomes, calls = case
        answer = "保留中文原文\n第二行：按原请求回答"
        await press(pipe, "\x1b[200~" + answer + "\x1b[201~")
        assert app.band.buffer.text == answer and outcomes == []
        await press(pipe, "\r")
        await assert_answer(controller, request, outcomes, {"notes": answer})


@bounded
async def test_ac_ui_073(tmp_path):
    async with question_case(tmp_path, {"id": "notes", "prompt": "填写说明"}) as case:
        app, pipe, controller, request, outcomes, calls = case
        await press(pipe, "\x03")
        await reached(lambda: controller.state.turn_state == "cancelled")
        expired = [event for event in controller.state.events if event["kind"] == "question_resolved"]
        assert len(expired) == 1 and expired[0]["request_id"] == request["request_id"]
        assert expired[0]["state"] == "expired"
        assert not await controller.app.invoke("respond_question", {"request_id": request["request_id"], "answers": {"notes": "旧答案"}})
        assert (await controller.app.invoke("list_questions", {"session_id": request["session_id"]}))["questions"] == []
        assert len(calls) == 1 and outcomes == []


@pytest.mark.parametrize("operation", ["back", "cancel", "answer"])
@bounded
async def test_ac_ui_074(tmp_path, monkeypatch, operation):
    authorization_calls = []

    async def forbidden(self, request_id, decision):
        authorization_calls.append((request_id, decision))
        raise AssertionError("问题回答不能调用工具授权")

    monkeypatch.setattr(Application, "respond_approval", forbidden)
    async with question_case(tmp_path, choice_question()) as (app, pipe, controller, request, outcomes, calls):
        if operation == "back":
            await press(pipe, "\x1b")
            assert app.pop is None
            assert await controller.app.invoke("get_question", {"request_id": request["request_id"]}) is not None
            assert not any(event["kind"] == "question_resolved" for event in controller.state.events)
            assert len(calls) == 1 and outcomes == []
            await press(pipe, "\x03")
        elif operation == "cancel":
            await press(pipe, "\x03")
        else:
            await press(pipe, "\r")
            await assert_answer(controller, request, outcomes, {"destination": "local"})
        if operation != "answer":
            await reached(lambda: controller.state.turn_state == "cancelled")
        assert authorization_calls == []
        assert not any(event["kind"].startswith("approval_") for event in controller.state.events)
        resolved = [event for event in controller.state.events if event["kind"] == "question_resolved"]
        assert len(resolved) == 1 and resolved[0]["state"] == ("answered" if operation == "answer" else "expired")


@bounded
async def test_ac_ui_075(tmp_path):
    async with child_case(tmp_path) as (app, pipe, controller, release):
        await reached(lambda: len(controller.state.agents) == 2)
        root = controller.state.session_id
        child = next(agent["session_id"] for agent in controller.state.agents.values() if agent.get("depth"))
        payload = {"project_id": controller.project_id, "session_id": child}
        before = await controller.app.invoke("read_session", payload)
        await send(app, "/history " + child)
        assert "子会话只读" in str(app.pop.data.details)
        assert "continue" not in {item.id for item in app.pop.choices}
        assert (await controller.perform_popup("continue", app.pop.data.target)).kind == "error"
        assert controller.state.session_id == root
        assert await controller.app.invoke("read_session", payload) == before


async def finish_usage(app, controller):
    await send(app, "公开计量测试")
    await reached(lambda: controller.state.turn_state == "succeeded")
    await app.printer.drain()


@bounded
async def test_ac_ui_086(tmp_path):
    async with usage_case(tmp_path) as (app, pipe, controller, requests):
        for kind in ("help", "tasks", "agents", "ask", "history"):
            await app.open_popup(kind)
            controller.state.notice = "未知操作，请检查输入"
            controller.changed()
            assert "selected-model" in plain(app.status_text(180))
            assert app.pop.data.kind == kind
            app.close_popup()
        assert requests == []


@pytest.mark.parametrize("width", [8, 20, 40, 80, 120, 180, 300])
@bounded
async def test_ac_ui_087(tmp_path, width):
    async with usage_case(tmp_path, model="中文模型界面宽字符" * 8, provider="中文连接标签" * 8,
                          permission_mode="danger-full-access") as (app, pipe, controller, requests):
        rendered = plain(app.status_text(width))
        assert all(cell_len(row) <= width for row in rendered.split("\n"))
        if width >= 40:
            assert "⏵⏵" in rendered
        if width == 300:
            assert "应用" not in rendered and "中文连接标签" not in rendered
        assert requests == []


@bounded
async def test_ac_ui_088(tmp_path, capsys):
    marker = "PRIVATE_API_MARKER"
    async with usage_case(tmp_path) as (app, pipe, controller, requests):
        await finish_usage(app, controller)
        for kind in ("help", "tasks", "agents", "ask", "history"):
            await app.open_popup(kind)
            text = printed(app) + plain(app.panel_text(100, 30)) + plain(app.status_text(180))
            assert marker not in text
            app.close_popup()
        assert requests[0].headers["authorization"] == "Bearer " + marker
        assert marker not in json.dumps(controller.spec.model_transport.request_options)
        output = capsys.readouterr()
        assert marker not in output.out + output.err


@bounded
async def test_ac_ui_089(tmp_path, monkeypatch):
    usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
    async with usage_case(tmp_path, usage) as (app, pipe, controller, requests):
        await finish_usage(app, controller)
        before = len(requests)

        def forbidden(*args, **kwargs):
            pytest.fail("底栏刷新不可启动外部命令")

        monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
        event = next(event for event in controller.state.events if event["kind"] == "model_output")
        committed = list(app.printed)
        for _ in range(5):
            controller.state.apply(event)
            controller.changed()
            app.status_text(180)
            await asyncio.sleep(0.02)
        assert len(requests) == before and list(app.printed) == committed


@bounded
async def test_ac_ui_090(tmp_path):
    async with usage_case(tmp_path) as (app, pipe, controller, requests):
        await finish_usage(app, controller)
        line = plain(app.status_text(180))
        assert controller.state.model_usage is None
        assert "用量" not in line and "0%" not in line and "░" not in line
        assert "真实计量正文" in printed(app)


@bounded
async def test_ac_ui_091(tmp_path):
    async with usage_case(tmp_path, {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}, maximum=None) as case:
        app, pipe, controller, requests = case
        await finish_usage(app, controller)
        line = plain(app.status_text(180))
        assert "未声明" in line and "200k" not in line
        assert "%" not in line and "░" not in line


@pytest.mark.parametrize("cached", [None, 0, 20, 64])
@bounded
async def test_ac_ui_092(tmp_path, cached):
    usage = {"input_tokens": 64, "output_tokens": 12, "total_tokens": 76}
    if cached is not None:
        usage["input_tokens_details"] = {"cached_tokens": cached}
    async with usage_case(tmp_path, usage, maximum=128) as (app, pipe, controller, requests):
        await finish_usage(app, controller)
        output = next(event for event in controller.state.events if event["kind"] == "model_output")
        assert output["usage"]["input_tokens"] == 64 and output["usage"]["input_includes_cache"] is True
        assert output["usage"].get("cache_read_input_tokens") == cached
        assert "50% · 128" in plain(app.status_text(180)) and "64 tokens" in plain(app.status_text(180))
        assert "真实计量正文" in printed(app)


@bounded
async def test_ac_ui_093(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        entered.set()
        await release.wait()
        return usage_response({"input_tokens": 99, "output_tokens": 1, "total_tokens": 100})

    async with usage_case(tmp_path, maximum=100, handler=handler) as (app, pipe, controller, requests):
        try:
            await send(app, "挂住旧轮")
            old_session = controller.state.session_id
            await entered.wait()
            await send(app, "/new")
            release.set()
            await reached(lambda: any(event["kind"] == "model_output" for event in controller._latest_frames.get(old_session, {}).values()))
            assert controller.state.session_id is None and controller.state.model_usage is None
            line = plain(app.status_text(180))
            assert "99%" not in line and "用量" not in line and "%" not in line
        finally:
            release.set()


@bounded
async def test_ac_ui_094(tmp_path):
    async with usage_case(tmp_path) as (app, pipe, controller, requests):
        info = controller.spec.model_transport.request_options
        empty = build_statusline(controller.state, info, 200, uptime_s=120).plain
        assert "应用" not in empty and "轮次" not in empty
        await finish_usage(app, controller)
        first = build_statusline(controller.state, info, 200, uptime_s=120).plain
        second = build_statusline(controller.state, info, 200, uptime_s=180).plain
        assert first == second
        assert "应用" not in first and "轮次" not in first


@pytest.mark.parametrize("used,color", [(0, "green"), (49, "green"), (50, "magenta"), (69, "magenta"),
                                         (70, "yellow"), (89, "yellow"), (90, "red"), (100, "red"), (125, "red")])
@bounded
async def test_ac_ui_095(tmp_path, used, color):
    usage = {"input_tokens": used, "output_tokens": 2, "total_tokens": used + 2}
    async with usage_case(tmp_path, usage, maximum=100) as (app, pipe, controller, requests):
        await finish_usage(app, controller)
        result = build_statusline(controller.state, controller.spec.model_transport.request_options, 200)
        assert f"{min(100, used)}% · 100" in result.plain and f"{used} tokens" in result.plain
        assert any(str(span.style) == color and "%" in result.plain[span.start:span.end] for span in result.spans)
        assert ("超限" in result.plain) == (used > 100)
        output = next(event for event in controller.state.events if event["kind"] == "model_output")
        assert output["usage"]["input_tokens"] == used


@bounded
async def test_ac_ui_097(tmp_path):
    async with tool_case(tmp_path, arguments={"command": "printf '标准输出证据\\n'"}) as (app, pipe, controller):
        assert "标准输出证据" in printed(app) and "标准输出：" not in printed(app)


@bounded
async def test_ac_ui_098(tmp_path):
    async with tool_case(tmp_path, arguments={"command": "printf '标准错误证据\\n' >&2"}) as (app, pipe, controller):
        assert "\u200d标准错误证据" in printed(app)


@bounded
async def test_ac_ui_099(tmp_path):
    async with tool_case(tmp_path, arguments={"command": "printf '失败证据\\n' >&2; false"}) as (app, pipe, controller):
        result = next(event["result"] for event in controller.state.events if event["kind"] == "tool_result")
        assert result["value"]["exit_code"] == 1 and "Exit code 1" in printed(app)


@bounded
async def test_ac_ui_100(tmp_path):
    async with tool_case(tmp_path, "read_file", {"name": "missing.txt"}) as (app, pipe, controller):
        result = next(event["result"] for event in controller.state.events if event["kind"] == "tool_result")
        assert result["state"] == "failed" and result["code"] in printed(app)


@pytest.mark.parametrize("name,arguments,identity", [
    ("bash", {"command": "printf '命令正文\\n'"}, "printf"),
    ("read_file", {"name": "read.txt"}, "read.txt"),
])
@bounded
async def test_ac_ui_101(tmp_path, name, arguments, identity):
    async with tool_case(tmp_path, name, arguments) as (app, pipe, controller):
        assert identity in printed(app)
        events = [event for event in controller.state.events if event["kind"] in {"tool_queued", "tool_started", "tool_result"}]
        assert events and all(identity in event.get("display", "") for event in events)


@bounded
async def test_ac_ui_102(tmp_path):
    async with tool_case(tmp_path, arguments={"command": "printf '重开历史工具输出\\n'"}) as (app, pipe, controller):
        root, project = controller.state.session_id, controller.project_id
    async with interface(tmp_path, profile="history", project_id=project, session_id=root) as (app, pipe, controller):
        await reached(lambda: "重开历史工具输出" in printed(app))
        assert "重开历史工具输出" in printed(app) and "printf" in printed(app) and "标准输出：" not in printed(app)
        assert controller.state.is_history


@bounded
async def test_ac_ui_103(tmp_path):
    async with tool_case(tmp_path, arguments={"command": "printf '%05000d' 0"}) as (app, pipe, controller):
        text = printed(app)
        assert "[output truncated to 4096 characters]" in text
        assert "0" * 4500 not in text and "0" * 100 in text


@bounded
async def test_ac_ui_104(tmp_path):
    command = "printf '正常输出\\napi_key=secret-unique-value\\n\\033[2J'"
    async with tool_case(tmp_path, arguments={"command": command}) as (app, pipe, controller):
        text = printed(app)
        assert "正常输出" in text and "标准输出：" not in text
        assert "secret-unique-value" not in text and "\x1b" not in text
        result = next(event["result"] for event in controller.state.events if event["kind"] == "tool_result")
        assert "secret-unique-value" in result["value"]["stdout"]


@bounded
async def test_ac_ui_151(tmp_path):
    import hashlib
    digest = hashlib.sha256("文件真实正文".encode()).hexdigest()
    arguments = {"name": "read.txt", "old_text": "真实", "new_text": "改过", "expected_sha256": digest}
    async with tool_case(tmp_path, "edit_file", arguments) as (app, pipe, controller):
        event = next(item for item in controller.state.events if item["kind"] == "tool_result")
        printed_text = printed(app)
        assert event["result"]["state"] == "succeeded" and "@@" not in str(event["result"])
        assert "@@" in event["patch"] and "-真实" in event["patch"] and "+改过" in event["patch"]
        assert "⏺ edit_file(read.txt)" in printed_text and "-真实" in printed_text and "+改过" in printed_text
        assert (tmp_path / "workspace" / "read.txt").read_text(encoding="utf-8") == "文件改过正文"


@bounded
async def test_ac_ui_108(tmp_path):
    entered = asyncio.Event()

    async def model(request):
        entered.set()
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "停止当前轮")
        await entered.wait()
        draft(app, "保留草稿", 2)
        await press(pipe, "\x03")
        await reached(lambda: controller.state.turn_state == "cancelled")
        assert app.band.buffer.text == "保留草稿" and app.band.buffer.cursor_position == 2
        assert controller.state.mode != "closed"


@bounded
async def test_ac_ui_112(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await press(pipe, "/res\t")
        assert app.band.buffer.text == "/resume" and app.pop is None
        assert controller.state.session_id is None
        help_view = (await controller.execute_command("/help")).payload
        assert any(item.id == "/resume" and "继续" in item.detail for item in help_view.items)


@bounded
async def test_ac_ui_113(tmp_path):
    project, root, headers = await saved(tmp_path, child=True)
    other_project, other, _ = await saved(tmp_path, "other-workspace")
    assert project != other_project and any(item.get("depth", 0) for item in headers)
    async with interface(tmp_path, project_id=project) as (app, pipe, controller):
        await send(app, "/resume")
        assert app.pop.data.kind == "resume"
        assert {item.id for item in app.pop.data.items} == {root}
        assert app.pop.data.items[0].label == "原始用户输入"
        assert other not in str(app.pop.data)
        assert controller.state.session_id is None


@bounded
async def test_ac_ui_114(tmp_path):
    project, root, _ = await saved(tmp_path)
    async with interface(tmp_path, project_id=project) as (app, pipe, controller):
        await send(app, "/resume")
        assert app.pop.data.kind == "resume"
        await press(pipe, "\x1b[B\x1b[A\r")
        await reached(lambda: controller.state.session_id == root)
        assert app.pop is None and not controller.is_read_only


@pytest.mark.parametrize("same_root", [False, True])
@bounded
async def test_ac_ui_115(tmp_path, same_root):
    project, root, _ = await saved(tmp_path)
    requests = []

    async def model(request):
        requests.append(request)
        yield "不得请求"

    async with interface(tmp_path, model, project_id=project) as (app, pipe, controller):
        if same_root:
            await controller.select(root)
        payload = {"project_id": project, "session_id": root}
        before = await controller.app.invoke("read_session", payload)
        await send(app, "/resume " + root)
        assert controller.state.session_id == root and requests == []
        assert await controller.app.invoke("read_session", payload) == before
        assert app.pop is None and not controller.is_read_only
        assert app.band.buffer.text == ""


@bounded
async def test_ac_ui_116(tmp_path):
    project, root, _ = await saved(tmp_path)
    requests = []

    async def model(request):
        requests.append(request)
        yield "真正续聊回复"

    async with interface(tmp_path, model, project_id=project) as (app, pipe, controller):
        await send(app, "/resume " + root)
        assert requests == []
        await send(app, "接着原先的问题")
        await reached(lambda: "真正续聊回复" in printed(app))
        assert controller.state.session_id == root
        assert "原始用户输入" in str(requests[0]["messages"])
        assert "根会话已保存正文" in str(requests[0]["messages"])


@pytest.mark.parametrize("target", ["child", "unknown", "other-project"])
@bounded
async def test_ac_ui_117(tmp_path, target):
    project, root, headers = await saved(tmp_path, child=True)
    _, other, _ = await saved(tmp_path, "other-workspace")
    child = next(item["session_id"] for item in headers if item.get("depth", 0))
    identity = {"child": child, "unknown": "missing-session", "other-project": other}[target]
    async with interface(tmp_path, project_id=project) as (app, pipe, controller):
        await controller.select(root)
        text = "/resume " + identity
        before = await controller.app.invoke("read_session", {"project_id": project, "session_id": root})
        await send(app, text)
        assert controller.state.session_id == root and app.band.buffer.text == text
        assert "无法" in controller.state.notice or "只读" in controller.state.notice
        assert await controller.app.invoke("read_session", {"project_id": project, "session_id": root}) == before


@pytest.mark.parametrize("with_id", [False, True])
@bounded
async def test_ac_ui_118(tmp_path, with_id):
    project, root, _ = await saved(tmp_path)
    async with interface(tmp_path, profile="history", project_id=project) as (app, pipe, controller):
        payload = {"project_id": project, "session_id": root}
        before = await controller.app.invoke("read_session", payload)
        text = "/resume" + (" " + root if with_id else "")
        await send(app, text)
        assert "只读" in controller.state.notice and app.band.buffer.text == text
        assert controller.state.session_id is None
        assert await controller.app.invoke("read_session", payload) == before


@bounded
async def test_ac_ui_119(tmp_path):
    project, root, _ = await saved(tmp_path)
    async with interface(tmp_path, project_id=project) as (app, pipe, controller):
        await controller.select(root)
        await app.printer.drain()
        draft(app, "保留草稿", 2)
        before = list(app.printed)
        await app.open_popup("resume")
        await press(pipe, "\x1b")
        assert controller.state.session_id == root and app.band.buffer.text == "保留草稿"
        assert app.band.buffer.cursor_position == 2 and list(app.printed) == before


@bounded
async def test_ac_ui_120(tmp_path):
    project, root, _ = await saved(tmp_path)
    entered = asyncio.Event()

    async def model(request):
        entered.set()
        await asyncio.Event().wait()
        yield "不得完成"

    async with interface(tmp_path, model, project_id=project) as (app, pipe, controller):
        await send(app, "保持旧根活跃")
        await entered.wait()
        active = controller.state.session_id
        await send(app, "/resume " + root)
        assert controller.state.session_id == root and active != root
        events = await controller.app.invoke("read_session", {"project_id": project, "session_id": active})
        assert not any(event["kind"] == "terminal" for event in events["events"])
        assert not controller._observers[active].done()


@bounded
async def test_ac_ui_121(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        await send(app, "/resume")
        assert app.pop is not None and not app.pop.data.items
        assert "没有可继续" in str(app.pop.data.details)
        assert await controller.sessions() == [] and controller.state.session_id is None


@pytest.mark.parametrize("text", ["/resume first second", "/resume --next", "/resume\nother"])
@bounded
async def test_ac_ui_122(tmp_path, text):
    requests = []

    async def model(request):
        requests.append(request)
        yield "不得执行"

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, text)
        assert app.band.buffer.text == text and controller.state.session_id is None and requests == []
        assert "参数" in controller.state.notice


@bounded
async def test_ac_ui_154(tmp_path):
    import shlex
    script = tmp_path / "statusline.py"
    script.write_text("import json,sys\nprint(json.load(sys.stdin)['permission_mode'])\n", encoding="utf-8")
    command = shlex.join([sys.executable, str(script)])
    async with interface(tmp_path, permission_mode="workspace-write", statusline_command=command) as (app, pipe, controller):
        await reached(lambda: "workspace-write" in plain(app.status_text(180)) and "accept edits" in plain(app.status_text(180)))
        assert "Clash" not in plain(app.status_text(180))


@bounded
async def test_ac_ui_155(tmp_path):
    async with interface(tmp_path) as (app, pipe, controller):
        controller.state.select("skill-root")
        controller.state.apply({"kind": "skill_listing", "session_id": "skill-root", "seq": 9100, "is_initial": True, "skill_count": 9})
        controller.state.apply({"kind": "skill_listing", "session_id": "skill-root", "seq": 9101, "is_initial": False, "skill_count": 2})
        await app.printer.drain()
        assert "2 skills available" in printed(app)
        assert "9 skills" not in printed(app)
