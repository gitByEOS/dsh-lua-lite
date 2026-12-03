"""纯视觉投影与唯一Pop快照；不执行会话、任务或权限业务。"""

from dataclasses import dataclass, field

from rich.console import Console
from rich.text import Text

from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.state import safe_text
from dsh_lua.channels.tui.content import tool_identity


_LABELS = {"queued": "排队", "running": "运行", "succeeded": "完成", "failed": "失败",
           "cancelled": "已取消", "stopping": "正在停止", "pending": "等待答复",
           "idle": "空闲", "scheduled": "准备执行", "settled": "已结算"}
_ACTIVE = {"queued", "running", "stopping", "scheduled", "pending"}


@dataclass
class ViewSnapshot:
    draft: str
    cursor_position: int
    session_id: str | None


@dataclass
class PopView:
    data: object
    selected: int = 0
    query: str = ""
    checked: set[str] = field(default_factory=set)
    answers: dict = field(default_factory=dict)
    question_index: int = 0
    scroll_y: float = 0

    @property
    def choices(self):
        return self.data.items + tuple(self.data.details.get("actions", ()))

    @property
    def question(self):
        questions = self.data.details.get("questions", ())
        return questions[self.question_index] if self.question_index < len(questions) else None


def animation_frame(elapsed, state):
    if state not in {"running", "stopping"}:
        return {"waiting": ("▪", theme.ASK_ACCENT), "succeeded": ("✓", theme.SUCCESS),
                "failed": ("×", theme.FAILED), "cancelled": ("−", theme.CANCELLED)}.get(state, ("·", theme.MUTED))
    phase = int(max(0, elapsed) / theme.ANIMATION_INTERVAL) % len(theme.PULSE_FRAMES)
    frame = theme.PULSE_FRAMES[phase]
    return ("·", "✢", "✶", "✳", "✻")[frame], theme.PULSE_COLORS[frame]


def work_summary(state, elapsed):
    agents = [agent for agent in state.agents.values() if agent.get("depth", 0) and agent.get("state") in _ACTIVE]
    if not state.current_turns and not agents:
        return []
    visual_state = "waiting" if state.approvals or state.questions else "stopping" if state.turn_state == "stopping" else "running"
    mark, color = animation_frame(elapsed, visual_state)
    title = "等待你的答复" if visual_state == "waiting" else "正在停止当前轮次" if visual_state == "stopping" else "正在处理"
    rows = [Text(f"{mark} {title}", style=color)]
    details = []
    for (session, turn, call), tool in state.tools.items():
        if state.current_turns.get(session) == turn and tool.get("state") in _ACTIVE:
            details.append(f"工具 {tool_identity(tool)} · {_LABELS.get(tool['state'], tool['state'])}")
    details.extend(f"Agent {safe_text(agent.get('name', ''))} · {_LABELS.get(agent['state'], agent['state'])}" for agent in agents)
    rows.extend(Text("  └ " + line, style=theme.TEXT) for line in details[:5])
    if len(details) > 5:
        rows[0].append(f" · 另有{len(details) - 5}项", style=theme.MUTED)
    return rows


def transcript_text(value):
    text = Text(safe_text(value))
    start = 0
    for line in text.plain.splitlines(keepends=True):
        if line.startswith("你："):
            text.stylize(theme.ASK_ACCENT, start, start + 2)
        start += len(line)
    return text


def pop_detail_lines(view, width):
    console = Console(width=max(1, width), color_system="truecolor")
    source = "\n".join(safe_text(line) for line in view.data.details.get("lines", ()))
    return list(Text(source, style=theme.MUTED).wrap(console, max(1, width - 2))) if source else []


def _choice_row(label, detail, is_selected, width):
    row = Text("› " if is_selected else "  ", style=theme.HIGHLIGHT if is_selected else theme.MUTED)
    row.append(safe_text(label), style=f"bold {theme.SELECTED}" if is_selected else theme.TEXT)
    if detail:
        row.append("  " + safe_text(detail), style=theme.MUTED)
    row.truncate(max(1, width), overflow="ellipsis")
    return row


def _question_rows(view, width, visible_rows):
    question = view.question
    title = Text(f"  {view.question_index + 1}/{len(view.data.details['questions'])} {safe_text(question['prompt'])}", style=theme.TEXT)
    title.truncate(max(1, width), overflow="ellipsis")
    rows = [title]
    options = question.get("options", ())
    limit = max(0, visible_rows - 1)
    start = max(0, min(view.selected - limit // 2, len(options) - limit))
    for index in range(start, min(len(options), start + limit)):
        option = options[index]
        mark = "[x] " if option["id"] in view.checked else "[ ] " if question.get("multiple") else ""
        rows.append(_choice_row(mark + option["label"], "", index == view.selected, width))
    if not options and limit:
        rows.append(Text("  在下方输入答案，Enter继续", style=theme.MUTED))
    return rows


def pop_text(view, width, visible_rows=8):
    text = Text("─ " + safe_text(view.data.title) + " ", style=theme.ASK_ACCENT)
    text.truncate(max(1, width), overflow="ellipsis")
    text.append("─" * max(0, width - text.cell_len), style=theme.INPUT_RULE)
    if view.question is not None:
        return Text("\n").join([text, *_question_rows(view, width, visible_rows)])
    choices = view.choices
    details = pop_detail_lines(view, width)
    choice_limit = min(len(choices), max(1, visible_rows // 2))
    detail_limit = max(0, visible_rows - choice_limit)
    offset = min(max(0, int(view.scroll_y)), max(0, len(details) - detail_limit))
    rows = [Text("  ") + row for row in details[offset:offset + detail_limit]]
    start = max(0, min(view.selected - choice_limit // 2, len(choices) - choice_limit))
    rows.extend(_choice_row(choices[index].label, choices[index].detail, index == view.selected, width)
                for index in range(start, min(len(choices), start + choice_limit)))
    if not choices and not details:
        rows.append(Text("  暂无内容", style=theme.MUTED))
    return Text("\n").join([text, *rows])


def command_text(candidates, selected, width, query, visible_rows=8):
    text = Text("─ 命令 ", style=theme.INPUT_RULE)
    text.append("─" * max(0, width - text.cell_len))
    if not candidates:
        text.append("\n  没有匹配的命令", style="#d78700")
        return text
    limit = max(1, min(8, visible_rows))
    start = max(0, min(selected - limit // 2, len(candidates) - limit))
    for index in range(start, min(len(candidates), start + limit)):
        candidate = candidates[index]
        text.append("\n" + ("› " if index == selected else "  "), style=theme.HIGHLIGHT)
        style = theme.SUCCESS if query.strip() == candidate.name else "yellow"
        text.append(candidate.name, style=f"bold {style}" if index == selected else style)
        text.append("  " + candidate.description, style=theme.TEXT)
        if candidate.availability:
            text.append(" · " + candidate.availability, style=theme.MUTED)
    return text
