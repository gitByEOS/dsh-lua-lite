"""底栏纯投影内部验证，不构造成功业务事实。"""

from rich.cells import cell_len

from dsh_lua.channels.tui.state import TuiState
from dsh_lua.channels.tui.statusline import build_statusline


def test_missing_usage_is_unavailable_not_zero():
    state = TuiState()
    info = {"model": "模型", "provider": "甲", "max_context": 128000, "permission_mode": "read-only", "approval_policy": "ask"}
    result = build_statusline(state, info, 140, 65)
    assert "[模型] · 128k" in result.plain
    assert "用量" not in result.plain and "0%" not in result.plain and "窗口" not in result.plain
    assert "只读" not in result.plain and "询问" not in result.plain and "应用" not in result.plain


def test_unknown_capacity_does_not_gain_default():
    result = build_statusline(TuiState(), {"model": "模型"}, 140)
    assert "未声明" in result.plain and "200k" not in result.plain


def test_narrow_line_keeps_danger_and_pending_without_overflow():
    state = TuiState()
    state.approvals["request"] = {}
    info = {"model": "超长模型名称" * 10, "provider": "超长连接名称" * 10, "permission_mode": "danger-full-access", "approval_policy": "never"}
    for width in (0, 5, 12, 20, 40, 80, 160):
        line = build_statusline(state, info, width, 999)
        assert all(cell_len(row) <= width for row in line.plain.split("\n"))
        if width >= 20:
            assert "⏵⏵" in line.plain and "待答1" in line.plain


def test_history_has_no_executable_model_or_old_jobs():
    state = TuiState()
    state.is_history = True
    state.jobs[("old", "job")] = {"status": "running"}
    line = build_statusline(state, {"model": "历史模型", "max_context": 200000}, 140)
    assert "未选择执行模型" in line.plain and "任务1" not in line.plain and "只读" in line.plain
    assert "历史模型" not in line.plain


def test_non_default_modes_use_claude_footer():
    state = TuiState()
    write = build_statusline(state, {"model": "模型", "permission_mode": "workspace-write", "approval_policy": "ask"}, 160)
    danger = build_statusline(state, {"model": "模型", "permission_mode": "danger-full-access", "approval_policy": "never"}, 160)
    assert "⏵⏵ accept edits on (shift+tab to cycle)" in write.plain
    assert "⏵⏵ bypass permissions on (shift+tab to cycle)" in danger.plain
    assert "询问" not in write.plain and "不询问" not in danger.plain
    assert any(str(span.style) == "bright_magenta" for span in write.spans)
    assert any(str(span.style) == "bright_red" for span in danger.spans)
    assert any(str(span.style) == "bright_black" and "shift+tab" in write.plain[span.start:span.end] for span in write.spans)


def test_real_usage_flows_through_http_lua_and_statusline(tmp_path):
    import asyncio
    import json
    import httpx
    from dsh_lua import ApplicationSpec, RunInput, open_application
    from dsh_lua.host.model_http import make_transport
    async def run():
        packet = {"type": "response.completed", "response": {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "真实成功正文"}]}],
            "usage": {"input_tokens": 64, "output_tokens": 12, "total_tokens": 76,
                      "input_tokens_details": {"cached_tokens": 20}}}}
        def respond(request):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="data: " + json.dumps(packet) + "\n\n")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "模型", None)
            async with open_application(ApplicationSpec(model_transport=transport, project_home=tmp_path / "home")) as application:
                handle = await application.start_turn(RunInput("内部计量链"))
                state = TuiState()
                state.select(handle.session_id)
                async for frame in handle.frames():
                    state.apply(frame)
                assert (await handle.result())["state"] == "succeeded"
                assert state.model_usage["cache_read_input_tokens"] == 20
                result = build_statusline(state, {"model": "模型", "max_context": 128}, 160, 100)
                assert "50% · 128" in result.plain and "64 tokens" in result.plain
                assert any(str(span.style) == "magenta" for span in result.spans)
                assert "真实成功正文" in state.transcript()
    asyncio.run(run())
