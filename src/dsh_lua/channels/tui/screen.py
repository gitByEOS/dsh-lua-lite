"""纯视觉投影与唯一Pop快照；不执行会话、任务或权限业务。"""

from dataclasses import dataclass, field

from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.state import safe_text
from dsh_lua.channels.tui.terminal import terminal_colors
from dsh_lua.channels.tui.content import SgrStyle, _STDERR_MARK, combine_style, sgr_plain, tool_identity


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


def transcript_text(value, width=80):
    if str(value).startswith(theme.REPLY_MARK + " ") and "\n  ⎿ " in str(value):
        return _tool_text(str(value))
    plain = safe_text(value)
    if plain.startswith("> "):
        line = Text()
        line.append("> ", style=f"{theme.MUTED} on {theme.USER_BAR}")
        line.append(plain[2:], style=f"{theme.TEXT} on {theme.USER_BAR}")
        return line
    if plain.startswith(theme.REPLY_MARK + " "):
        return _reply_text(plain[len(theme.REPLY_MARK) + 1:], width)
    if plain.startswith(theme.WORKED_MARK + " "):
        return Text(plain, style=theme.MUTED)
    return Text(plain)


def _reply_text(body, width):
    """助手正文按 Markdown 排在两格宽的槽里，续行也从第 2 列开始。"""
    width = max(4, int(width))
    inner = max(4, width - 3)
    # 只给宽度时，dumb 终端会把 Rich 宽度退回 80，标题会被截在左边的空格里。
    console = Console(width=inner, height=10000, force_terminal=True, color_system=terminal_colors()[1], highlight=False)
    kept = []
    for segments in console.render_lines(Markdown(body), pad=False):
        line = Text()
        for segment in segments:
            if not segment.text:
                continue
            line.append(segment.text, style=_reply_style(segment.style))
        line.rstrip()
        kept.append(line)
    while kept and not kept[-1].plain:
        kept.pop()
    if not kept:
        return Text(theme.REPLY_MARK + " ", style=theme.TEXT)
    text = Text()
    room = width - 3
    for index, line in enumerate(kept):
        if index:
            text.append("\n")
        text.append(theme.REPLY_MARK + " " if index == 0 else "  ", style=theme.TEXT)
        if line.cell_len > room:
            line.truncate(room)
        text.append(line)
    return text


def _reply_style(style):
    """行内代码和代码块不铺黑底。Rich 默认 markdown.code 是 cyan on black。"""
    if style is None or str(style) in {"", "none", "None"}:
        return theme.TEXT
    bgcolor = getattr(style, "bgcolor", None)
    if bgcolor is None or getattr(bgcolor, "is_default", False):
        return style
    bare = style.copy()
    bare._bgcolor = None
    bare._ansi = None
    bare._hash = None
    bare._style_definition = None
    return bare


def _tool_text(plain):
    """unified diff 和标准错误由界面上色，工具自己的 SGR 叠加上去。"""
    lines = plain.split("\n")
    block = Text()
    mark = theme.REPLY_MARK + " "
    rest = lines[0][len(mark):]
    name, separator, tail = rest.partition("(")
    block.append(mark, style=theme.TEXT)
    block.append(name, style=f"bold {theme.TEXT}")
    if separator:
        block.append(separator + tail, style=theme.TEXT)
    # git diff 的标准输出保持原文。只有文件更新补丁才铺 Claude 的暗色行底。
    paint_diff = name == "edit_file"
    mode, seen_hunk, sgr = None, False, SgrStyle()
    for line in lines[1:]:
        block.append("\n")
        gutter, content = ("  ⎿ ", line[4:]) if line.startswith("  ⎿ ") else ("    ", line[4:]) if line.startswith("    ") else ("", line)
        if gutter:
            block.append(gutter, style=theme.MUTED)
        visible = content[len(_STDERR_MARK):] if content.startswith(_STDERR_MARK) else content
        probe = _STDERR_MARK + sgr_plain(visible) if content.startswith(_STDERR_MARK) else sgr_plain(visible)
        mode, seen_hunk, base = _line_style(probe, mode, seen_hunk, paint_diff)
        for piece, overlay in sgr.feed(visible):
            block.append(piece, style=combine_style(base, overlay))
    return block


def _line_style(content, mode, seen_hunk, paint_diff):
    if content.startswith(_STDERR_MARK):
        return "err", seen_hunk, theme.FAILED
    if content.startswith(("Exit code ", "Error: ", "[output")):
        return None, seen_hunk, theme.TEXT
    if content.startswith(("@@", "diff --git ", "--- ", "+++ ")):
        return mode, True, theme.MUTED
    if paint_diff and seen_hunk and content.startswith("+") and not content.startswith("+++"):
        return mode, seen_hunk, f"{theme.TEXT} on {theme.DIFF_ADD}"
    if paint_diff and seen_hunk and content.startswith("-") and not content.startswith("---"):
        return mode, seen_hunk, f"{theme.TEXT} on {theme.DIFF_DEL}"
    return mode, seen_hunk, theme.TEXT


def pop_detail_lines(view, width):
    console = Console(width=max(1, width), color_system="truecolor")
    source = "\n".join(safe_text(line) for line in view.data.details.get("lines", ()))
    return list(Text(source, style=theme.MUTED).wrap(console, max(1, width - 2))) if source else []


def _choice_row(label, detail, is_selected, width):
    row = Text("› " if is_selected else "  ", style=theme.HIGHLIGHT if is_selected else theme.MUTED)
    row.append(safe_text(label), style=theme.HIGHLIGHT if is_selected else theme.TEXT)
    if detail:
        row.append("  " + safe_text(detail), style=theme.HIGHLIGHT if is_selected else theme.MUTED)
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
    return rows


def pop_text(view, width, visible_rows=8):
    text = Text("─ " + safe_text(view.data.title) + " ", style=theme.ASK_ACCENT)
    text.truncate(max(1, width), overflow="ellipsis")
    text.append("─" * max(0, width - text.cell_len), style=theme.INPUT_RULE)
    if view.question is not None:
        return Text("\n").join([text, *_question_rows(view, width, visible_rows)])
    choices = view.choices
    details = pop_detail_lines(view, width)
    # 先放下条目，剩下的行才给详情。没有的行不留空。
    budget = max(0, visible_rows)
    reserve = 1 if details and choices and budget else 0
    choice_limit = min(len(choices), max(0, budget - reserve))
    detail_limit = min(len(details), max(0, budget - choice_limit))
    offset = min(max(0, int(view.scroll_y)), max(0, len(details) - detail_limit))
    rows = [Text("  ") + row for row in details[offset:offset + detail_limit]]
    start = max(0, min(view.selected - choice_limit // 2, len(choices) - choice_limit))
    rows.extend(_choice_row(choices[index].label, choices[index].detail, index == view.selected, width)
                for index in range(start, min(len(choices), start + choice_limit)))
    if not choices and not details:
        rows.append(Text("  暂无内容", style=theme.MUTED))
    return Text("\n").join([text, *rows])


def _fit_line(row, width):
    row.truncate(max(1, width), overflow="ellipsis")
    return row


def _take_cells(text, width):
    if width <= 0:
        return ""
    taken = []
    for char in text:
        if Text("".join(taken) + char).cell_len > width:
            break
        taken.append(char)
    return "".join(taken)


def _ellipsis(text, width):
    if Text(text).cell_len <= width:
        return text
    if width <= 1:
        return "…"
    return _take_cells(text, width - 1) + "…"


def _command_lines(candidate, picked, width, name_width):
    """说明放得下就同一行。放不下续到下一行，最多两行。"""
    prefix = "› " if picked else "  "
    pad = " " * (name_width - Text(candidate.name).cell_len + 2)
    tail = candidate.description
    if candidate.availability and candidate.availability != "可用":
        tail += " · " + candidate.availability
    mark = theme.HIGHLIGHT if picked else theme.MUTED
    name_style = theme.HIGHLIGHT if picked else theme.TEXT
    tail_style = theme.HIGHLIGHT if picked else theme.MUTED
    indent = Text(prefix + candidate.name + pad).cell_len
    first = _take_cells(tail, max(0, width - indent))
    row = Text(prefix, style=mark)
    row.append(candidate.name, style=name_style)
    row.append(pad)
    if first:
        row.append(first, style=tail_style)
    lines = [_fit_line(row, width)]
    rest = tail[len(first):]
    if rest:
        extra = Text(" " * min(indent, max(0, width - 1)))
        extra.append(_ellipsis(rest, max(1, width - indent)), style=tail_style)
        lines.append(_fit_line(extra, width))
    return lines


# 斜杠候选和业务弹出层共用。条目多少不改变这块高度。
POP_PANEL_ROWS = 9


def command_text(candidates, selected, width, query, visible_rows=8):
    header = _fit_line(Text("─ 命令 ", style=theme.INPUT_RULE), width)
    gap = width - header.cell_len
    if gap > 0:
        header.append("─" * gap, style=theme.INPUT_RULE)
    lines = [header]
    if not candidates:
        lines.append(_fit_line(Text("  没有匹配的命令", style=theme.TEXT), width))
        return Text("\n").join(lines)
    limit = max(1, min(8, max(1, visible_rows - 1)))
    start = max(0, min(selected - limit // 2, len(candidates) - limit))
    shown = candidates[start:min(len(candidates), start + limit)]
    name_width = max(Text(item.name).cell_len for item in shown)
    for offset, candidate in enumerate(shown):
        lines.extend(_command_lines(candidate, start + offset == selected, width, name_width))
    return Text("\n").join(lines)
