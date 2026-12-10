"""终端投影只消费公开事实，预览不升级为历史。"""

from dsh_lua.channels.tui.state import TuiState, safe_text


def fact(kind, seq, **fields):
    return {"kind": kind, "session_id": "root", "root_session_id": "root", "turn_id": "turn",
            "seq": seq, "event_id": seq, **fields}


def test_preview_revisions_commit_and_late_preview():
    state = TuiState()
    state.select("root")
    state.apply(fact("accepted", 1))
    state.apply({"kind": "preview", "session_id": "root", "turn_id": "turn", "stream_id": "stream",
                 "revision": 2, "text": "当前正文"})
    state.apply({"kind": "preview", "session_id": "root", "turn_id": "turn", "stream_id": "stream",
                 "revision": 1, "text": "旧正文"})
    assert "当前正文" in state.transcript() and "旧正文" not in state.transcript()
    state.apply(fact("assistant", 2, text="提交正文"))
    state.apply(fact("terminal", 3, state="succeeded"))
    state.apply({"kind": "preview", "session_id": "root", "turn_id": "turn", "stream_id": "stream",
                 "revision": 3, "text": "迟到正文"})
    assert "提交正文" in state.transcript() and "当前正文" not in state.transcript()
    assert "迟到正文" not in state.transcript() and state.turn_state == "succeeded"


def test_bounded_facts_deduplicate_and_keep_source():
    state = TuiState(capacity=3)
    state.select("root")
    for seq in range(1, 7):
        event = fact("assistant", seq, text=f"正文{seq}")
        state.apply(event)
        state.apply(event)
    assert len(state.events) == 3
    assert [event["seq"] for event in state.events] == [4, 5, 6]
    assert state.event_cursor == 6
    assert state.transcript().count("正文6") == 1


def test_tools_and_children_have_independent_keys():
    state = TuiState()
    state.select("root")
    state.apply(fact("tool_started", 1, call_id="same", name="read_file"))
    state.apply({**fact("tool_started", 2, call_id="same", name="read_file"), "session_id": "child"})
    state.apply(fact("tool_result", 3, call_id="same", name="read_file", result={"state": "succeeded"}))
    assert state.tools[("root", "turn", "same")]["state"] == "succeeded"
    assert state.tools[("child", "turn", "same")]["state"] == "running"


def test_model_usage_does_not_mix_child_compaction_or_previous_turn():
    state = TuiState()
    state.select("root")
    state.apply(fact("accepted", 1))
    state.apply(fact("model_output", 2, usage={"input_tokens": 64}, purpose="conversation"))
    assert state.model_usage == {"input_tokens": 64}
    state.apply({**fact("model_output", 3, usage={"input_tokens": 999}), "session_id": "child"})
    state.apply(fact("model_output", 4, usage={"input_tokens": 1000}, purpose="compaction"))
    assert state.model_usage == {"input_tokens": 64}
    state.apply(fact("model_input", 5, purpose="conversation"))
    assert state.model_usage is None
    state.apply(fact("model_output", 6, purpose="conversation"))
    assert state.model_usage is None


def test_untrusted_control_sequences_and_markup_remain_text():
    assert safe_text("你好\x1b[2J\x1b]52;c;secret\x07[red]文本\x00") == "你好[red]文本"
    link = "\x9d8;id=16286595;docs/rules/git_commit.md\x9c提交规则\x9d8;;\x9c"
    assert safe_text("按仓库的" + link) == "按仓库的提交规则"
    assert safe_text("按仓库的\x1b]8;id=16286595;docs/rules/git_commit.md提交规则\x1b]8;;") == "按仓库的提交规则"
    assert safe_text("标题\x1b]0;窗口标题\x07后") == "标题后"
    assert safe_text("中\r\n文\t尾") == "中\n文\t尾"
    assert safe_text("👩‍💻") == "👩‍💻"
