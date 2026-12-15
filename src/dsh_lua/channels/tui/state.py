"""终端视图投影：只保留有界公开事实与可丢预览。"""

from collections import OrderedDict
from copy import deepcopy

from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.content import public_text, safe_text, tool_label, tool_result_text

_LABELS = {"queued": "排队", "running": "运行", "succeeded": "完成", "failed": "失败",
           "cancelled": "已取消", "stopping": "正在停止", "pending": "等待批准",
           "idle": "空闲", "scheduled": "准备执行", "settled": "已结算"}


def committed_text(event, selected_session):
    kind = event["kind"]
    if kind in {"input", "assistant", "inbox"} and isinstance(event.get("text"), str):
        body = ("消息 " if kind == "inbox" else "") + safe_text(event["text"])
        if event.get("session_id") != selected_session:
            body = f"{event.get('session_id', '')[:8]} {body}"
        mark = "> " if kind == "input" and event.get("session_id") == selected_session else theme.REPLY_MARK + " "
        return mark + body
    if kind == "tool_result":
        return _tool_block(event)
    if kind == "terminal" and event.get("state") == "succeeded":
        duration = _clock(event.get("elapsed_ms"))
        if duration is not None:
            return f"{theme.WORKED_MARK} Worked for {duration}"
    if kind == "terminal":
        return f"[{event.get('session_id', '')[:8]} {_LABELS.get(event['state'], event['state'])}]"
    if kind == "skill_listing":
        return _skill_line(event)
    if kind == "model/notice" and isinstance(event.get("text"), str):
        return safe_text(event["text"])
    return ""


def _skill_line(event):
    """只有明确的非初始附件才显示计数。"""
    if event.get("is_initial") is not False:
        return ""
    count = event.get("skill_count")
    if type(count) is not int or count < 0:
        return ""
    return f"{count} skills available"


def _tool_block(event):
    """已结算工具挂在对话符号下，字段仍用公开投影。"""
    heading = f"{theme.REPLY_MARK} {tool_label(event)}"
    parts = []
    detail = tool_result_text(event.get("result", {}))
    if detail:
        parts.append(detail)
    patch = event.get("patch")
    if isinstance(patch, str) and patch:
        parts.append(public_text(patch))
    if not parts:
        return heading
    rows = "\n".join(parts).split("\n")
    hung = ["  ⎿ " + rows[0]]
    hung.extend("    " + row for row in rows[1:])
    return heading + "\n" + "\n".join(hung)


def _clock(elapsed_ms):
    if type(elapsed_ms) not in {int, float} or elapsed_ms < 0:
        return None
    seconds = int(elapsed_ms // 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes}m"
    if minutes:
        return f"{minutes}m{seconds}s"
    return f"{seconds}s"


class TuiState:
    def __init__(self, capacity=500):
        self.capacity = capacity
        self.session_id = None
        self.root_session_id = None
        self.events = []
        self.previews = {}
        self.tools = OrderedDict()
        self.agents = {}
        self.jobs = {}
        self.model_usage = None
        self.approvals = OrderedDict()
        self.questions = OrderedDict()
        self.terminal_turns = set()
        self.current_turns = {}
        self.event_cursor = 0
        self.history_cursor = 0
        self.turn_state = "idle"
        self.notice = "输入提示词开始对话"
        self.mode = "ready"
        self.draft = ""
        self.is_history = False
        self.is_child = False
        self.on_fact = lambda event: None

    def select(self, session_id, *, root_session_id=None, is_child=False):
        self.session_id = session_id
        self.root_session_id = root_session_id or session_id
        self.events.clear()
        self.previews.clear()
        self.tools.clear()
        self.agents.clear()
        self.jobs.clear()
        self.model_usage = None
        self.approvals.clear()
        self.questions.clear()
        self.terminal_turns.clear()
        self.current_turns.clear()
        self.event_cursor = self.history_cursor = 0
        self.turn_state = "idle"
        self.is_child = is_child

    def apply(self, frame):
        kind = frame["kind"]
        session, turn = frame.get("session_id"), frame.get("turn_id")
        if kind == "preview":
            self._preview(frame)
            return
        identity = (session, frame.get("seq"))
        if frame.get("seq") is not None and any((event.get("session_id"), event.get("seq")) == identity for event in self.events):
            return
        event = deepcopy({key: value for key, value in frame.items() if key not in {"_private", "event_key"}})
        self.events.append(event)
        del self.events[:-self.capacity]
        self.event_cursor = max(self.event_cursor, frame.get("event_id", 0))
        if kind == "accepted":
            self.current_turns[session] = turn
            if session == self.session_id:
                self.turn_state = "running"
                self.model_usage = None
        if session == self.session_id and frame.get("purpose") != "compaction":
            if kind == "model_input":
                self.model_usage = None
            elif kind == "model_output":
                self.model_usage = deepcopy(frame.get("usage"))
        if kind in {"assistant", "terminal"}:
            self.previews = {key: value for key, value in self.previews.items() if key[:2] != (session, turn)}
        if kind == "terminal":
            self.terminal_turns.add((session, turn))
            if len(self.terminal_turns) > self.capacity:
                retained = {(event.get("session_id"), event.get("turn_id")) for event in self.events}
                self.terminal_turns.intersection_update(retained)
            if self.current_turns.get(session) == turn:
                self.current_turns.pop(session, None)
            if session == self.session_id:
                self.turn_state = frame["state"]
        if kind in {"tool_queued", "tool_started", "tool_result"}:
            key = session, turn, frame["call_id"]
            state = {"tool_queued": "queued", "tool_started": "running"}.get(kind)
            self.tools[key] = {"name": frame.get("name", "工具"), "display": frame.get("display"),
                               "state": state or frame.get("result", {}).get("state", "failed")}
            while len(self.tools) > 100:
                self.tools.popitem(last=False)
        if kind == "approval_requested":
            self.approvals[frame["request_id"]] = event
        if kind == "approval_resolved":
            self.approvals.pop(frame["request_id"], None)
        if kind == "question_requested":
            self.questions[frame["request_id"]] = event
        if kind == "question_resolved":
            self.questions.pop(frame["request_id"], None)
        self.on_fact(event)

    def _preview(self, frame):
        identity = frame["session_id"], frame["turn_id"]
        if identity in self.terminal_turns:
            return
        key = (*identity, frame["stream_id"])
        old = self.previews.get(key)
        if old is None or frame["revision"] > old["revision"]:
            self.previews[key] = deepcopy(frame)

    def transcript(self):
        lines = []
        for event in self.events:
            text = committed_text(event, self.session_id)
            if text:
                lines.append(text)
        for frame in sorted(self.previews.values(), key=lambda item: item.get("channel") != "thinking"):
            if frame.get("channel") == "thinking":
                prefix = "思考 "
            else:
                mark = theme.REPLY_MARK
                prefix = f"{mark} " if frame["session_id"] == self.session_id else f"{mark} {frame['session_id'][:8]} "
            lines.append(prefix + safe_text(frame["text"]))
        return "\n\n".join(lines)

    def work_status(self):
        lines = [safe_text(self.notice)]
        for (session, turn, call), tool in list(self.tools.items())[-8:]:
            lines.append(f"工具 {safe_text(tool['name'])} {session[:8]}/{turn[:6]}/{safe_text(call)}：{_LABELS.get(tool['state'], tool['state'])}")
        for agent in self.agents.values():
            if agent.get("depth", 0):
                lines.append(f"子代理 {safe_text(agent.get('name', ''))} {agent['session_id'][:8]}：{_LABELS.get(agent['state'], safe_text(agent['state']))}")
        for (owner, job_id), job in self.jobs.items():
            lines.append(f"后台 {owner[:8]}/{safe_text(job_id)}：{_LABELS.get(job['status'], safe_text(job['status']))}")
        return "\n".join(lines)
