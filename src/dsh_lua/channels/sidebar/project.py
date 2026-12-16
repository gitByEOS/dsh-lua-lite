"""把已经公开的事件帧投影成侧栏 JSON。入参是字典，不持有应用。"""

import json
from pathlib import Path

_STATIC = Path(__file__).resolve().parent / "static"
_FILES = ("sidebar.js", "sidebar.css", "markdown.js", "tools.js", "contract.js")
_TOOL_PHASES = {"tool_started", "tool_queued", "tool_result"}
_SKIPPED = {"question", "approval"}


def _diff_stat(patch):
    if not isinstance(patch, str):
        return None
    added = removed = 0
    for line in patch.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    if not added and not removed:
        return None
    return added, removed


def _tool(frame, phase):
    display = frame.get("display")
    item = {
        "kind": "tool",
        "phase": phase,
        "call_id": frame.get("call_id"),
        "name": frame.get("name") if isinstance(frame.get("name"), str) else "工具",
        "display": display if isinstance(display, str) else "",
    }
    stat = _diff_stat(frame.get("patch"))
    if stat:
        item["added"], item["removed"] = stat
    return item


def _project(frame):
    """只投影展示字段，身份统一在出口附加。"""
    kind = frame.get("kind") if isinstance(frame, dict) else None
    if kind == "input" and isinstance(frame.get("text"), str):
        return {"kind": "user", "text": frame["text"]}
    if kind == "preview" and frame.get("channel") == "thinking":
        return {"kind": "thinking", "turn_id": frame.get("turn_id")}
    if kind == "preview" and frame.get("channel") == "answer" and isinstance(frame.get("text"), str):
        return {"kind": "draft", "turn_id": frame.get("turn_id"), "text": frame["text"]}
    if kind == "assistant" and isinstance(frame.get("text"), str):
        return {"kind": "draft", "turn_id": frame.get("turn_id"), "text": frame["text"]}
    if kind in _TOOL_PHASES:
        return _tool(frame, kind)
    if kind == "approval_requested":
        operation = frame.get("operation")
        label = operation if isinstance(operation, str) else json.dumps(operation, ensure_ascii=False)
        return {"kind": "approval", "request_id": frame.get("request_id"), "operation": label[:240]}
    if kind == "question_requested":
        questions = []
        for question in frame.get("questions") or []:
            if not isinstance(question, dict):
                continue
            item = {"id": question.get("id"), "prompt": question.get("prompt"), "multiple": question.get("multiple") is True}
            options = question.get("options")
            if isinstance(options, list):
                item["options"] = [
                    {"id": option.get("id"), "label": option.get("label")}
                    for option in options if isinstance(option, dict)
                ]
            questions.append(item)
        return {"kind": "question", "request_id": frame.get("request_id"), "questions": questions}
    if kind == "settled":
        return {"kind": "settled", "state": frame.get("state"), "code": frame.get("code")}
    return None


def _identity(frame):
    session, turn = frame.get("session_id"), frame.get("turn_id")
    if not isinstance(session, str) or not session or not isinstance(turn, str) or not turn:
        raise ValueError("侧栏事件缺少会话或轮次身份")
    if frame["kind"] == "preview":
        stream, revision = frame.get("stream_id"), frame.get("revision")
        if not isinstance(stream, str) or not stream or type(revision) is not int or revision < 1:
            raise ValueError("侧栏预览缺少流身份或有效修订")
        return json.dumps([session, turn, "preview", stream], separators=(",", ":"))
    seq = frame.get("seq")
    if type(seq) is not int or seq < 1:
        raise ValueError("侧栏事件缺少有效序列身份")
    return json.dumps([session, seq], separators=(",", ":"))


def project_event(frame):
    """公开帧转换为可直接重放的事件；已知帧缺身份明确拒绝。"""
    item = _project(frame)
    if item is None:
        return None
    item.update(id=_identity(frame), session_id=frame["session_id"], turn_id=frame["turn_id"])
    if frame["kind"] == "preview":
        item["revision"] = frame["revision"]
    return item


def project_session_events(events):
    """铺回一段历史。提问和批准不重放。"""
    projected = []
    for frame in events:
        item = project_event(frame)
        if item and item["kind"] not in _SKIPPED:
            projected.append(item)
    return projected


def render_sidebar_assets(dest_dir):
    """把侧栏脚本和样式复制到目标目录。"""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    for name in _FILES:
        target = dest / name
        target.write_bytes((_STATIC / name).read_bytes())
