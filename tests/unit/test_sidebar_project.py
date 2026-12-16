"""侧栏投影是纯函数，不碰应用。"""

from dsh_lua.channels.sidebar import project_event, project_session_events
from dsh_lua.channels.sidebar.schema import KINDS
import pytest


def frame(kind, seq=1, **fields):
    return {"kind": kind, "session_id": "session", "turn_id": "turn", "seq": seq, **fields}


def test_ac_sb_001():
    frames = [
        frame("input", text="第一轮"),
        frame("assistant", 2, text="第一轮回答"),
        frame("input", 3, turn_id="other", text="第二轮"),
        frame("assistant", 4, turn_id="other", text="第二轮回答"),
    ]
    history = project_session_events(frames)
    assert history == [project_event(item) for item in frames]
    assert len({item["id"] for item in history}) == 4
    preview = frame("preview", channel="answer", stream_id="stream", revision=1, text="草稿")
    updated = {**preview, "revision": 2, "text": "完整草稿"}
    assert project_event(preview)["id"] == project_event(updated)["id"]
    assert project_event(updated)["revision"] == 2
    with pytest.raises(ValueError, match="身份"):
        project_event({"kind": "input", "text": "缺身份"})
    assert project_event({"kind": "unknown"}) is None


@pytest.mark.parametrize("fields", [
    {"session_id": ""}, {"turn_id": None}, {"seq": True}, {"seq": 0},
])
def test_known_event_rejects_invalid_identity(fields):
    with pytest.raises(ValueError, match="身份"):
        project_event({**frame("input", text="正文"), **fields})


def test_projection_preserves_stream_and_call_identity():
    first = project_event(frame("preview", channel="answer", stream_id="first", revision=1, text="草稿"))
    second = project_event(frame("preview", channel="answer", stream_id="second", revision=1, text="草稿"))
    assert first["id"] != second["id"]
    tool = project_event(frame("tool_started", call_id="call", name="bash"))
    assert tool["call_id"] == "call"
    assert tool["turn_id"] == "turn"
    with pytest.raises(ValueError, match="身份|修订"):
        project_event(frame("preview", channel="answer", text="正文"))


def test_export_contains_every_module(tmp_path):
    from dsh_lua.channels.sidebar import render_sidebar_assets

    render_sidebar_assets(tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == {
        "sidebar.js", "sidebar.css", "markdown.js", "tools.js", "contract.js",
    }
    assert 'from "./contract.js"' in (tmp_path / "sidebar.js").read_text()


def test_tool_result_counts_patch_lines():
    event = project_event(frame("tool_result", **{
        "call_id": "c1",
        "name": "edit_file",
        "display": "static/game.js",
        "patch": "--- a/game.js\n+++ b/game.js\n@@\n-old\n+new\n+more\n",
    }))
    assert event["kind"] in KINDS
    assert event["added"] == 2
    assert event["removed"] == 1
    assert "patch" not in event


def test_approval_operation_is_capped():
    event = project_event(frame("approval_requested", request_id="a1", operation="x" * 300))
    assert event["kind"] == "approval"
    assert len(event["operation"]) == 240


def test_history_drops_questions_and_approvals():
    events = project_session_events([
        frame("input", text="你好"),
        frame("question_requested", 2, request_id="q", questions=[]),
        frame("approval_requested", 3, request_id="a", operation="bash"),
        frame("assistant", 4, text="好"),
    ])
    assert [item["kind"] for item in events] == ["user", "draft"]
