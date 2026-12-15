"""命令和Pop内部路由验证，不代替产品入口验收。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from dsh_lua import ApplicationError, ApplicationSpec
from dsh_lua.channels.tui.app import TuiApp
from dsh_lua.channels.tui.controller import TuiController


class FakeApplication:
    def __init__(self):
        self.calls = []
        self.headers = [
            {"session_id": "root", "root_session_id": "root", "depth": 0},
            {"session_id": "child", "root_session_id": "root", "depth": 1, "name": "worker"},
            {"session_id": "other", "root_session_id": "other", "depth": 0},
        ]
        self.events = []
        self.approvals = {}
        self.cancelled = []
        self.killed = []

    async def invoke(self, operation, payload):
        self.calls.append((operation, payload.copy()))
        if operation == "list_sessions":
            return {"sessions": self.headers}
        if operation == "list_agents":
            if payload["session_id"] != "root":
                raise ApplicationError("agent_not_found")
            return {"agents": [dict(item, state="running") for item in self.headers[:2]]}
        if operation == "job_list":
            return {"jobs": [{"job_id": "job-" + payload["session_id"], "status": "running", "label": "后台任务"}]}
        if operation == "job_observe":
            return {"job_id": payload["job_id"], "status": "running", "stdout": {"text": "输出", "next_offset": 6, "is_truncated": False}, "stderr": {"text": "", "next_offset": 0, "is_truncated": False}}
        if operation == "job_kill":
            self.killed.append(payload)
            return {"job_id": payload["job_id"], "status": "stopping"}
        if operation in {"read_events", "read_tree_events"}:
            key = "after_seq" if operation == "read_events" else "after_event_id"
            return {"events": self.events, "next_" + key: max([item.get("seq", 0) for item in self.events] or [payload.get(key, 0)])}
        if operation == "list_questions":
            raise ApplicationError("unknown_application_operation")
        if operation == "model_selection":
            return None
        raise AssertionError(operation)

    async def get_approval(self, request_id):
        return self.approvals.get(request_id)

    async def respond_approval(self, request_id, decision):
        self.calls.append(("respond_approval", {"request_id": request_id, "decision": decision}))
        return self.approvals.pop(request_id, None) is not None

    async def cancel_turn(self, session, turn):
        self.cancelled.append((session, turn))
        return True


def controller(profile="backend"):
    value = TuiController(ApplicationSpec(profile=profile), project_id="project")
    value.app = FakeApplication()
    value.state.select("root")
    value.state.current_turns["root"] = "turn"
    value.state.turn_state = "running"
    return value


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.mark.parametrize("text", ["/unknown", "/help extra", "/new extra", "/stop extra", "/quit extra", "/tasks a b", "/history --bad", "/agents\nchild"])
def test_invalid_commands_never_submit(text):
    value = controller()
    value.state.draft = text
    result = run(value.execute_command(text))
    assert result.kind == "error"
    assert value.state.draft == text
    assert value.app.calls == []


def test_text_classification_and_escape_preserve_original():
    value = controller()
    submitted = []
    async def submit(text):
        submitted.append(text)
        return True
    value.submit = submit
    for text in ("普通\n文本", "  //help\n正文"):
        assert run(value.execute_command(text)).kind == "submitted"
    assert submitted == ["普通\n文本", "  /help\n正文"]


def test_command_rows_align_descriptions_without_the_ready_mark():
    from dsh_lua.channels.tui.commands import CommandCandidate
    from dsh_lua.channels.tui.screen import command_text

    short = CommandCandidate("/ask", "短说明", "可用")
    long = CommandCandidate("/history", "长说明", "当前没有可停止的根轮次")
    text = command_text([short, long], 0, 80, "/")
    lines = text.plain.split("\n")
    ask = lines[1].index("短说明")
    history = lines[2].index("长说明")
    assert "" not in lines
    assert ask == history
    assert "可用" not in text.plain
    assert "当前没有可停止的根轮次" in text.plain
    assert "yellow" not in [str(span.style) for span in text.spans]


def test_slash_menu_reopens_after_escape_when_the_text_changes():
    value = TuiController(ApplicationSpec(profile="backend"), project_id="project")
    with create_pipe_input() as pipe:
        screen = TuiApp(value, input=pipe, output=DummyOutput())
        screen._view_state = "ready"
        screen.band.buffer.text = "/"
        assert screen._is_command_open and screen.hint_text() == ""
        screen.close_popup()
        assert not screen._is_command_open
        screen.band.buffer.text = ""
        screen.band.buffer.text = "/"
        assert screen._is_command_open


def test_command_row_keeps_the_description_on_one_line():
    from rich.cells import cell_len

    from dsh_lua.channels.tui.commands import CommandCandidate
    from dsh_lua.channels.tui.screen import command_text

    item = CommandCandidate("/switch-chat", "当用户需要切换会话并交接" * 8, "可用")
    text = command_text([item], 0, 24, "/")
    lines = text.plain.split("\n")
    assert len(lines) == 3 and lines[1].startswith("› /switch-chat")
    assert lines[2].startswith(" ") and lines[2].strip()
    assert all(cell_len(line) <= 24 for line in lines)
    assert "#bce4ff" in [str(span.style) for span in text.spans]


def test_candidates_are_fuzzy_read_only_and_registry_matches_help():
    value = controller()
    assert [item.name for item in value.command_candidates("/hs")] == ["/history"]
    assert value.command_candidates("/zzzz") == []
    assert value.app.calls == []
    popup = run(value.execute_command("/help")).payload
    assert {item.id for item in popup.items} == {item.name for item in value.command_candidates("/")}
    assert all(item.description and item.availability for item in value.command_candidates("/"))


def test_history_capabilities_explain_disabled_actions():
    value = controller("history")
    candidates = {item.name: item for item in value.command_candidates("/")}
    assert candidates["/new"].availability != "可用"
    assert candidates["/stop"].availability != "可用"
    assert run(value.execute_command("/new")).kind == "error"
    assert run(value.execute_command("/tasks")).payload.items == ()
    assert value.app.calls == []


def test_new_keeps_previous_root_and_draft_without_backend_calls():
    value = controller()
    value.state.draft = "未完成草稿"
    assert run(value.execute_command("/new")).kind == "new"
    assert value._drafts["root"] == "未完成草稿"
    assert value.state.session_id is None
    assert value.app.cancelled == []


def test_stop_captures_target_before_await():
    async def case():
        value = controller()
        entered, release = asyncio.Event(), asyncio.Event()
        async def cancel(session, turn):
            entered.set()
            await release.wait()
            value.app.cancelled.append((session, turn))
            return True
        value.app.cancel_turn = cancel
        stopping = asyncio.create_task(value.execute_command("/stop"))
        await entered.wait()
        value.state.select("other")
        value.state.current_turns["other"] = "other-turn"
        value.state.turn_state = "running"
        release.set()
        assert (await stopping).kind == "stopped"
        assert value.app.cancelled == [("root", "turn")]
        assert value.state.turn_state == "running"
    run(case())


def test_tasks_observe_without_consuming_and_stop_requires_bound_confirmation():
    value = controller()
    listing = run(value.open_popup("tasks"))
    assert len(listing.items) == 2
    detail = run(value.perform_popup("select", listing.target, "job-child")).payload
    assert any(operation == "job_observe" for operation, _ in value.app.calls)
    assert all(operation != "job_output" for operation, _ in value.app.calls)
    confirmation = run(value.perform_popup("stop", detail.target)).payload
    assert value.app.killed == []
    value.state.select("other")
    assert run(value.perform_popup("confirm", confirmation.target)).kind == "stopped"
    assert value.app.killed == [{"session_id": "child", "job_id": "job-child"}]
    assert run(value.perform_popup("confirm", confirmation.target)).kind == "error"


def test_agent_details_only_query_and_names_reject_ambiguity():
    value = controller()
    assert run(value.execute_command("/agents worker")).kind == "popup"
    assert value.state.session_id == "root"
    assert {operation for operation, _ in value.app.calls} <= {"list_agents", "read_events", "list_sessions"}
    value.app.headers[0]["name"] = "worker"
    assert run(value.execute_command("/agents worker")).kind == "error"
    assert run(value.execute_command("/agents other")).kind == "error"


def test_history_preview_pages_are_separate_and_child_continue_is_rejected():
    value = controller()
    value.app.events = [{"kind": "assistant", "session_id": "child", "turn_id": "old", "seq": 1, "text": "历史预览"}]
    popup = run(value.execute_command("/history child")).payload
    assert value.state.session_id == "root" and value.state.events == []
    assert "历史预览" in str(popup.details)
    assert run(value.perform_popup("continue", popup.target)).kind == "error"
    assert value.state.session_id == "root"
    again = run(value.execute_command("/history --next")).payload
    assert str(again.details).count("历史预览") == 1
    assert run(value.perform_popup("view", again.target)).kind == "popup"
    assert value.state.session_id == "child" and value.state.is_child


def test_viewing_root_does_not_enable_submission_until_explicit_continue():
    async def case():
        value = controller()
        popup = (await value.execute_command("/history other")).payload
        result = await value.perform_popup("view", popup.target)
        assert result.kind == "popup" and result.payload.kind == "closed"
        assert not await value.submit("只读记录不能直接发模型")
        assert value.is_read_only
        await value.perform_popup("continue", popup.target)
        assert not value.is_read_only
    run(case())


def test_history_next_without_preview_and_unrelated_session_are_rejected():
    value = controller()
    assert run(value.execute_command("/history --next")).kind == "error"
    assert run(value.execute_command("/history foreign")).kind == "error"


def test_ask_groups_approvals_and_unavailable_questions_and_rechecks_expiry():
    value = controller()
    request = {"request_id": "approval", "session_id": "root", "turn_id": "turn", "operation": "read_file", "state": "pending", "arguments": {"name": "read.txt", "api_key": "秘密凭据"}}
    value.state.approvals["approval"] = request
    value.app.approvals["approval"] = request
    popup = run(value.execute_command("/ask")).payload
    assert popup.details["lines"] == ()
    assert any(item.label.startswith("工具确认") for item in popup.items)
    detail = run(value.perform_popup("select", popup.target, "approval")).payload
    assert "秘密凭据" not in str(detail)
    assert detail.details["request_id"] == "approval"
    assert detail.details["session_id"] == "root"
    lines = detail.details["lines"]
    assert lines[0] == "工具：read_file"
    assert lines[1].startswith("参数：") and "read.txt" in lines[1]
    assert any(line.startswith("来源：") for line in lines[2:])
    assert all(not line.startswith(("request_id：", "session_id：", "turn_id：", "call_id：")) for line in lines)
    value.app.approvals.clear()
    assert run(value.perform_popup("allow", detail.target)).kind == "error"
    assert not any(operation == "respond_approval" for operation, _ in value.app.calls)


def test_quit_releases_without_a_confirmation_popup():
    value = controller()
    closed = []
    async def close():
        closed.append(True)
    value.close = close
    result = run(value.execute_command("/quit"))
    assert result.kind == "quit" and result.payload is None and result.message == "资源已释放"
    assert closed == [True]


def test_ask_still_finds_questions_after_new_context():
    async def case():
        value = controller()
        value._observers["root"] = None
        value.new_session()
        request = {"request_id": "question", "session_id": "root", "turn_id": "turn", "state": "pending", "questions": [{"id": "text", "prompt": "输入"}]}
        async def invoke(operation, payload):
            assert operation == "list_questions" and payload == {"session_id": "root"}
            return {"questions": [request]}
        value.app.invoke = invoke
        popup = (await value.execute_command("/ask")).payload
        assert [item.id for item in popup.items] == ["question"]
    run(case())


def test_question_answers_only_call_question_service_and_invalid_answers_can_retry():
    async def case():
        value = controller()
        request = {"request_id": "question", "session_id": "root", "turn_id": "turn", "state": "pending", "questions": [{"id": "choice", "prompt": "选择", "options": [{"id": "yes", "label": "是"}]}]}
        original = value.app.invoke
        attempts = []
        async def invoke(operation, payload):
            if operation == "list_questions":
                return {"questions": [request]}
            if operation == "get_question":
                assert set(payload) == {"request_id"}
                return request
            if operation == "respond_question":
                attempts.append(payload)
                if payload["answers"] != {"choice": "yes"}:
                    raise ApplicationError("invalid_question_answers")
                request["state"] = "answered"
                return True
            return await original(operation, payload)
        value.app.invoke = invoke
        detail = (await value.execute_command("/ask question")).payload
        assert detail.kind == "question"
        assert detail.details["request_id"] == "question"
        assert detail.details["session_id"] == "root"
        assert (await value.perform_popup("answer", detail.target, {"choice": "invalid"})).kind == "error"
        assert (await value.perform_popup("answer", detail.target, {"choice": "yes"})).kind == "popup"
        assert len(attempts) == 2
        assert all(set(item) == {"request_id", "answers"} for item in attempts)
        assert value.app.calls == []
    run(case())


class _SessionPages:
    def __init__(self):
        self.asked = []

    async def invoke(self, operation, payload):
        if operation == "list_sessions":
            return {"sessions": [
                {"session_id": "root", "root_session_id": "root", "depth": 0},
                {"session_id": "plain", "root_session_id": "plain", "depth": 0},
                {"session_id": "child", "root_session_id": "root", "depth": 1},
            ]}
        if operation == "read_tree_events":
            return {"events": [], "next_after_event_id": payload.get("after_event_id", 0)}
        if operation == "model_selection":
            self.asked.append(payload["session_id"])
            if payload["session_id"] == "plain":
                return None
            return {"provider": "网关", "model": "session-model", "reasoning_effort": "high"}
        if operation == "read_events":
            after = payload["after_seq"]
            if payload["session_id"] == "plain":
                return {"events": [{"kind": "user", "seq": 1}], "next_after_seq": 1}
            if after == 0:
                return {"events": [{"kind": "model_input", "event_id": 1, "seq": index} for index in range(1, 101)],
                        "next_after_seq": 100}
            return {"events": [
                {"kind": "model_input", "event_id": 9, "seq": 101, "purpose": "reply"},
                {"kind": "model_input", "event_id": 10, "seq": 102, "purpose": "compaction"},
            ], "next_after_seq": 102}
        raise AssertionError(operation)


def test_ac_ui_156():
    transport = SimpleNamespace(request_options={"model": "startup", "provider": "local", "effort": "low", "max_context": 8000})
    pages = _SessionPages()
    value = TuiController(ApplicationSpec(profile="backend", project_home=Path("/tmp"), model_transport=transport), project_id="project")
    value.app = pages
    value.state.select("root")

    async def case():
        refused = await value.resume_session("child")
        assert refused.kind == "error"
        assert value.session_route is None
        assert (await value.resume_session("root")).kind == "resumed"
        assert value.session_route == {"model": "session-model", "provider": "网关", "reasoning_effort": "high"}
        assert transport.request_options["model"] == "startup"
        value.new_session()
        assert value.session_route is None
        assert (await value.resume_session("plain")).kind == "resumed"
        assert value.session_route is None
        assert (await value.resume_session("root")).kind == "resumed"
        with create_pipe_input() as pipe:
            screen = TuiApp(value, input=pipe, output=DummyOutput())
            shown = screen.status_text(80).plain
        assert "session-model" in shown
        assert "secret" not in shown
        assert pages.asked == ["root", "plain", "root"]
        history = TuiController(ApplicationSpec(profile="history", project_home=Path("/tmp"), model_transport=transport), project_id="project")
        history.app = _SessionPages()
        await history.select("root")
        assert (await history.resume_session("root")).kind == "error"
        assert transport.request_options["model"] == "startup"

    run(case())


def test_ac_ui_157():
    class Pages:
        async def invoke(self, operation, payload):
            if operation == "list_sessions":
                return {"sessions": [{"session_id": "root", "root_session_id": "root", "depth": 0}]}
            if operation == "read_tree_events":
                after = payload["after_event_id"]
                if after == 0:
                    events = [{"kind": "step_end", "event_id": index, "seq": index, "session_id": "root", "turn_id": "old"}
                              for index in range(1, 101)]
                    events[0] = {"kind": "accepted", "event_id": 1, "seq": 1, "session_id": "root", "turn_id": "old"}
                    return {"events": events, "next_after_event_id": 100}
                if after == 100:
                    return {"events": [
                        {"kind": "terminal", "event_id": 101, "seq": 101, "session_id": "root", "turn_id": "old", "state": "failed"},
                        {"kind": "accepted", "event_id": 102, "seq": 102, "session_id": "root", "turn_id": "new"},
                        {"kind": "terminal", "event_id": 103, "seq": 103, "session_id": "root", "turn_id": "new", "state": "succeeded"},
                    ], "next_after_event_id": 103}
                return {"events": [], "next_after_event_id": after}
            if operation == "read_events":
                return {"events": [], "next_after_seq": payload.get("after_seq", 0)}
            if operation == "model_selection":
                return None
            raise AssertionError(operation)

    async def case():
        value = TuiController(ApplicationSpec(profile="backend", project_home=Path("/tmp")), project_id="project")
        value.app = Pages()
        assert (await value.resume_session("root")).kind == "resumed"
        assert value.state.turn_state == "succeeded"
        assert value.state.history_cursor == 103
        assert value.state.current_turns.get("root") is None
        viewed = TuiController(ApplicationSpec(profile="history"), project_id="project")
        viewed.app = Pages()
        await viewed.select("root")
        assert viewed.state.turn_state == "running"
        assert viewed.state.history_cursor == 100

    run(case())


def test_ac_ui_158():
    class App:
        def __init__(self):
            self.calls = []

        async def invoke(self, operation, payload):
            self.calls.append((operation, dict(payload)))
            if operation == "select_model" and payload["model"] == "gpt-6.2-astra":
                return {"provider": payload["provider"], "model": payload["model"]}
            if operation == "list_sessions":
                return {"sessions": [{"session_id": "root", "root_session_id": "root", "depth": 0}]}
            raise AssertionError(operation)

    async def case():
        transport = SimpleNamespace(request_options={"model": "startup", "provider": "Responses", "effort": "low"})
        value = TuiController(ApplicationSpec(profile="backend", model_transport=transport), project_id="project")
        value.app = App()
        value.state.select("root")
        assert (await value.execute_command("/model")).kind == "error"
        selected = await value.execute_command("/model gpt-6.2-astra")
        assert selected.kind == "model"
        assert value.session_route == {"model": "gpt-6.2-astra", "provider": "Responses"}
        assert value.app.calls == [("select_model", {"session_id": "root", "provider": "Responses", "model": "gpt-6.2-astra"})]
        assert transport.request_options["model"] == "startup"
        value.new_session()
        assert value.session_route is None

    run(case())


def test_ac_ui_160():
    value = TuiController(ApplicationSpec(profile="backend"), project_id="project")
    with create_pipe_input() as pipe:
        screen = TuiApp(value, input=pipe, output=DummyOutput())
        assert screen.band.content_height == 0
        assert screen.band.used_height < screen.band.height
        screen._is_command_open = True
        room = screen.band.height - screen.band._chrome_height()
        fixed = min(room, 9)
        assert screen.band.content_height == fixed
        screen._command_candidates = screen.controller.command_candidates("/q")
        assert screen.band.content_height == fixed
        assert screen.band.used_height == screen.band._chrome_height() + fixed
        assert screen.band.used_height <= screen.band.height


def test_ac_ui_161():
    from dsh_lua.channels.tui.popups import PopData, PopItem
    from dsh_lua.channels.tui.screen import PopView

    value = TuiController(ApplicationSpec(profile="backend"), project_id="project")
    with create_pipe_input() as pipe:
        screen = TuiApp(value, input=pipe, output=DummyOutput())
        screen._is_command_open = True
        slash = screen.band.content_height
        screen._is_command_open = False
        screen._pop = PopView(PopData("resume", "恢复会话", (PopItem("a", "ping", "08:04"),)))
        assert screen.band.content_height == slash
        assert screen.band.content_height == min(screen.band.height - screen.band._chrome_height(), 9)
        assert screen.band.used_height <= screen.band.height
