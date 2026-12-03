"""工具投影的白名单、脱敏与长度边界。"""

from dsh_lua.channels.tui.content import public_text, public_value, tool_result_text
from dsh_lua.channels.tui.state import TuiState


def test_tool_result_preserves_exit_error_and_both_channels():
    text = tool_result_text({"state": "succeeded", "value": {"stdout": "stdout正文", "stderr": "stderr正文", "exit_code": 1}})
    assert "退出码：1" in text and "标准输出：\nstdout正文" in text and "标准错误：\nstderr正文" in text
    assert "file_not_available" in tool_result_text({"state": "failed", "code": "file_not_available"})


def test_tool_result_keeps_structured_receipts_and_bounded_text():
    assert "job-safe" in tool_result_text({"state": "succeeded", "value": {"job_id": "job-safe", "status": "running"}})
    assert "正文" in tool_result_text({"state": "succeeded", "value": {"text": "正文"}})
    text = tool_result_text({"value": {"stdout": "长" * 5000, "is_truncated": True}})
    assert text.endswith("[结果过长，最多显示4096字符]") and len(text) < 4150
    assert "工具输出已截断" in tool_result_text({"value": {"stdout": "短", "is_truncated": True}})
    text = tool_result_text({"value": {"stdout": "长" * 5000, "stderr": "失败原因", "exit_code": 1, "is_truncated": True}})
    assert "失败原因" in text and "退出码：1" in text and "工具输出已截断" in text


def test_tool_content_redacts_without_mutating_source():
    value = {"password": "private-mark", "result": "https://user:pass@example.test/path?token=unique-value", "text": "api_key=hidden-marker\x1b[2J"}
    result = public_value(value)
    assert "private-mark" not in str(result) and "unique-value" not in str(result) and "hidden-marker" not in str(result)
    assert value["password"] == "private-mark" and "\x1b" in value["text"]
    assert public_text("普通中文👩‍💻") == "普通中文👩‍💻"


def test_identity_and_result_share_projection_without_private_fields():
    state = TuiState()
    state.select("root")
    state.apply({"kind": "tool_result", "seq": 1, "session_id": "root", "turn_id": "turn", "call_id": "call", "name": "bash",
                 "display": "printf token=private-token", "result": {"state": "succeeded", "value": {"stdout": "结果"}},
                 "_private": {"arguments": {"command": "never-show"}}})
    text = state.transcript()
    assert "printf" in text and "结果" in text
    assert "private-token" not in text and "never-show" not in text
