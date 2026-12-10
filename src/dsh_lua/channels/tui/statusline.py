"""最底部状态单行：只投影公开快照，不估算计量或执行外部动作。"""

from collections.abc import Mapping

from rich.cells import cell_len
from rich.text import Text

from dsh_lua.api import MAX_CONTEXT
from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.state import safe_text


def format_tokens(value):
    for unit, scale in (("m", 1000000), ("k", 1000)):
        if value >= scale and value % scale == 0:
            return f"{value // scale}{unit}"
    return str(value)


def _single_line(value):
    return " ".join(safe_text(value).split())


def _usage(state):
    usage = state.model_usage
    if not isinstance(usage, Mapping) or usage.get("input_includes_cache") is not True:
        return None
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if any(type(usage.get(key)) is not int or not 0 <= usage[key] <= MAX_CONTEXT for key in fields):
        return None
    if usage["total_tokens"] < max(usage["input_tokens"], usage["output_tokens"]):
        return None
    cached = usage.get("cache_read_input_tokens", 0)
    if type(cached) is not int or not 0 <= cached <= usage["input_tokens"]:
        return None
    return usage


def _pending(state):
    return len(state.approvals) + len(getattr(state, "questions", {}))


def _agents(state):
    if state.is_history:
        return 0
    return sum(bool(item.get("depth")) for item in state.agents.values())


def _mode_label(state, info):
    """默认只读对齐 Claude default，不占底栏。历史和子会话仍标只读。"""
    if state.is_history or state.is_child:
        return "只读", "dim"
    mode = info.get("permission_mode")
    if mode in (None, "read-only"):
        return None, None
    if mode == "workspace-write":
        return "⏵⏵ accept edits on", theme.MODE_ACCEPT
    if mode == "danger-full-access":
        return "⏵⏵ bypass permissions on", theme.MODE_BYPASS
    return "权限未提供", "dim"


def _percent_color(percent):
    if percent < 50:
        return "green"
    if percent < 70:
        return "magenta"
    if percent < 90:
        return "yellow"
    return "red"


def _model_line(state, info, width, *, bar, tokens):
    name = "未选择执行模型" if state.is_history else _single_line(info.get("model") or "未选择执行模型")
    result = Text("[" + name + "]", style="cyan")
    if state.is_history:
        return result
    maximum = info.get("max_context")
    declared = maximum if type(maximum) is int and 1 <= maximum <= MAX_CONTEXT else None
    usage = None if state.is_child else _usage(state)
    if declared is None:
        result.append(" · 未声明", style="dim")
        return result
    context = format_tokens(declared)
    if usage is None:
        result.append(" · " + context, style="dim")
        return result
    used = usage["input_tokens"]
    percent = used * 100 // declared
    color = _percent_color(percent)
    result.append(" ")
    if bar:
        filled = min(10, used * 10 // declared)
        result.append("█" * filled + "░" * (10 - filled) + " ", style=color)
    result.append(f"{min(percent, 100)}% · {context}", style=color)
    if used > declared:
        result.append(" 超限", style="bold red")
    if tokens:
        mark = f"{used} tokens"
        gap = width - cell_len(result.plain) - cell_len(mark)
        if gap >= 2:
            result.append(" " * gap + mark, style="dim")
    return result


def _footer_line(state, info, *, cycle):
    label, style = _mode_label(state, info)
    line = Text()
    if label:
        line.append(label, style=style)
        if cycle and style != "dim":
            line.append(" (shift+tab to cycle)", style="bright_black")
    extras = []
    agents = _agents(state)
    if agents:
        noun = "agent" if agents == 1 else "agents"
        extras.append((f"< {agents} {noun}", "dim"))
    pending = _pending(state)
    if pending:
        extras.append((f"待答{pending}", "bold cyan"))
    for text, piece_style in extras:
        if line.plain:
            line.append(" · ", style="dim")
        line.append(text, style=piece_style)
    return line if line.plain else None


def _fits(text, width):
    return all(cell_len(line) <= width for line in text.plain.split("\n"))


def _compose(state, info, width, *, bar, tokens, cycle):
    result = _model_line(state, info, width, bar=bar, tokens=tokens)
    footer = _footer_line(state, info, cycle=cycle)
    if footer is None:
        return result
    if cell_len(footer.plain) > width:
        short = Text()
        label, style = _mode_label(state, info)
        if label and style != "dim":
            short.append("⏵⏵", style=style)
        pending = _pending(state)
        if pending:
            if short.plain:
                short.append(" ")
            short.append(f"待答{pending}", style="bold cyan")
        footer = short if short.plain and cell_len(short.plain) <= width else None
    if footer is not None:
        result.append("\n")
        result.append_text(footer)
    return result


def build_statusline(state, model_info, width, uptime_s=0) -> Text:
    width = max(0, int(width))
    if width == 0:
        return Text()
    info = model_info if isinstance(model_info, Mapping) else {}
    for bar, tokens, cycle in ((True, True, True), (False, True, True), (False, False, True), (False, False, False)):
        line = _compose(state, info, width, bar=bar, tokens=tokens, cycle=cycle)
        if _fits(line, width):
            return line
    name = "未选择执行模型" if state.is_history else _single_line(info.get("model") or "未选择执行模型")
    model = Text("[" + name + "]", style="cyan")
    model.truncate(width, overflow="ellipsis")
    footer = _footer_line(state, info, cycle=False)
    if footer is not None and cell_len(footer.plain) > width:
        short = Text()
        label, style = _mode_label(state, info)
        if label and "⏵" in label:
            short.append("⏵⏵", style=style)
        pending = _pending(state)
        if pending:
            if short.plain:
                short.append(" ")
            short.append(f"待答{pending}", style="bold cyan")
        footer = short if short.plain and cell_len(short.plain) <= width else None
    if footer is not None and cell_len(model.plain) <= width:
        model.append("\n")
        model.append_text(footer)
    if _fits(model, width):
        return model
    result = Text("尺寸不足", style="yellow")
    result.truncate(width, overflow="ellipsis")
    return result
