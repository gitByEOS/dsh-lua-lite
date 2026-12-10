"""工具投影的白名单、脱敏与长度边界。"""

from dsh_lua.channels.tui.content import public_text, public_value, tool_result_text
from dsh_lua.channels.tui.screen import transcript_text
from dsh_lua.channels.tui.state import TuiState, committed_text


def test_tool_result_preserves_exit_error_and_both_channels():
    text = tool_result_text({"state": "succeeded", "value": {"stdout": "stdout正文", "stderr": "stderr正文", "exit_code": 1}})
    assert "Exit code 1" in text and "stdout正文" in text and "\u200dstderr正文" in text
    assert "file_not_available" in tool_result_text({"state": "failed", "code": "file_not_available"})


def test_tool_result_keeps_structured_receipts_and_bounded_text():
    assert "job-safe" in tool_result_text({"state": "succeeded", "value": {"job_id": "job-safe", "status": "running"}})
    assert "正文" in tool_result_text({"state": "succeeded", "value": {"text": "正文"}})
    text = tool_result_text({"value": {"stdout": "长" * 5000, "is_truncated": True}})
    assert text.endswith("[output truncated to 4096 characters]") and len(text) < 4150
    assert "[output truncated]" in tool_result_text({"value": {"stdout": "短", "is_truncated": True}})
    text = tool_result_text({"value": {"stdout": "长" * 5000, "stderr": "失败原因", "exit_code": 1, "is_truncated": True}})
    assert "失败原因" in text and "Exit code 1" in text and "[output truncated]" in text


def test_tool_content_redacts_without_mutating_source():
    value = {"password": "private-mark", "result": "https://user:pass@example.test/path?token=unique-value", "text": "api_key=hidden-marker\x1b[2J"}
    result = public_value(value)
    assert "private-mark" not in str(result) and "unique-value" not in str(result) and "hidden-marker" not in str(result)
    assert value["password"] == "private-mark" and "\x1b" in value["text"]
    assert public_text("普通中文👩‍💻") == "普通中文👩‍💻"


def test_reply_markdown_keeps_a_two_column_gutter():
    from rich.text import Text

    plain = transcript_text("⏺ 3").plain
    assert plain == "⏺ 3"
    painted = transcript_text("⏺ # 标题\n\n这是**粗体**和`code`。\n\n- 一项", width=40)
    lines = painted.plain.splitlines()
    assert lines[0].startswith("⏺ ")
    assert all(line.startswith("  ") for line in lines[1:])
    assert "**" not in painted.plain and "`" not in painted.plain
    assert "标题" in painted.plain and "粗体" in painted.plain
    code = transcript_text("⏺ 不要 `git add .`。", width=60)
    piece = next(span for span in code.spans if code.plain[span.start:span.end] == "git add .")
    assert "cyan" in str(piece.style) and getattr(piece.style, "bgcolor", None) is None
    wrapped = transcript_text("⏺ " + "很长" * 40, width=24)
    assert all(Text(line).cell_len <= 23 for line in wrapped.plain.splitlines())
    assert all(line.startswith(("⏺ ", "  ")) for line in wrapped.plain.splitlines())


def test_ac_ui_149():
    event = {"kind": "tool_result", "name": "bash", "display": "git diff",
             "result": {"state": "succeeded", "value": {
                 "exit_code": 0, "stderr": "warn",
                 "stdout": "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1 +1 @@\n-old\n+new\n"}}}
    text = committed_text(event, "root")
    assert text.startswith("⏺ bash(git diff)\n  ⎿ Exit code 0")
    assert "\u200dwarn" in text and "标准输出：" not in text and "标准错误：" not in text
    painted = transcript_text(text)
    styles = {painted.plain[span.start:span.end]: str(span.style) for span in painted.spans}
    assert "bold" in styles["bash"]
    assert " on " not in styles["+new"] and " on " not in styles["-old"]
    assert "e06c75" in styles["warn"].replace("#", "")
    secret = committed_text({"kind": "tool_result", "name": "edit_file", "display": "note.txt",
                             "result": {"state": "succeeded", "value": {"name": "note.txt"}},
                             "patch": "@@\n-api_key=hidden-marker\n+ok\n"}, "root")
    assert "hidden-marker" not in secret and "+ok" in secret
    edited = transcript_text(committed_text({"kind": "tool_result", "name": "edit_file", "display": "note.txt",
                                             "result": {"state": "succeeded", "value": {"name": "note.txt"}},
                                             "patch": "@@\n-旧行\n+新行\n"}, "root"))
    edited_styles = {edited.plain[span.start:span.end]: str(span.style) for span in edited.spans}
    assert "225c2b" in edited_styles["+新行"].replace("#", "")
    assert "5f0000" in edited_styles["-旧行"].replace("#", "")


def test_gray_terminal_keeps_diff_delete_red(monkeypatch):
    from rich.text import Text

    from dsh_lua.channels.tui.terminal import formatted
    from dsh_lua.channels.tui.theme import DIFF_DEL, TEXT

    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("PROMPT_TOOLKIT_COLOR_DEPTH", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    ansi = formatted(Text("-old", style=f"{TEXT} on {DIFF_DEL}"), 20).value
    assert "48;5;52" in ansi and "48;5;88" not in ansi and "48;5;89" not in ansi and "48;2;" not in ansi


def test_ac_ui_152():
    event = {"kind": "tool_result", "name": "bash", "display": "printf",
             "result": {"value": {"exit_code": 0, "stdout": "\x1b[31mred\x1b[0mok\x1b[2J\x1b]52;c;secret\x07"}}}
    text = committed_text(event, "root")
    assert "\x1b[31m" in text and "\x1b[2J" not in text and "\x1b]" not in text
    painted = transcript_text(text)
    assert "redok" in painted.plain and "\x1b" not in painted.plain
    styles = {painted.plain[span.start:span.end]: str(span.style) for span in painted.spans}
    assert "red" in styles["red"]
    link = "\x9d8;id=16286595;docs/rules/git_commit.md\x9c提交规则\x9d8;;\x9c"
    linked = transcript_text(committed_text(
        {"kind": "tool_result", "name": "bash", "display": "printf",
         "result": {"value": {"stdout": "前" + link + "\x1b[31m红\x1b[0m"}}}, "root"))
    assert linked.plain.endswith("前提交规则红") and "8;id" not in linked.plain and "8;;" not in linked.plain
    colored = transcript_text(committed_text(
        {"kind": "tool_result", "name": "bash", "display": "printf",
         "result": {"value": {"stdout": "\x1b[38;2;1;2;3mX"}}}, "root"))
    assert "010203" in str(colored.spans)


def test_identity_and_result_share_projection_without_private_fields():
    state = TuiState()
    state.select("root")
    state.apply({"kind": "tool_result", "seq": 1, "session_id": "root", "turn_id": "turn", "call_id": "call", "name": "bash",
                 "display": "printf token=private-token", "result": {"state": "succeeded", "value": {"stdout": "结果"}},
                 "_private": {"arguments": {"command": "never-show"}}})
    text = state.transcript()
    assert "printf" in text and "结果" in text
    assert "private-token" not in text and "never-show" not in text


def test_skill_listing_only_shows_a_real_non_initial_count():
    event = {"kind": "skill_listing", "skill_count": 2, "is_initial": False}
    assert committed_text(event, "root") == "2 skills available"
    assert committed_text({**event, "is_initial": True, "skill_count": 9}, "root") == ""
    assert committed_text({**event, "skill_count": None}, "root") == ""
    assert committed_text({"kind": "skill_listing", "skill_count": 2}, "root") == ""
