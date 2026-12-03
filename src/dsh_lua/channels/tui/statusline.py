"""最底部状态单行：只投影公开快照，不估算计量或执行外部动作。"""

from collections.abc import Mapping
import math

from rich.cells import cell_len
from rich.text import Text

from dsh_lua.api import MAX_CONTEXT
from dsh_lua.channels.tui.state import safe_text


_STATES = {"idle": "空闲", "running": "运行", "stopping": "正在停止", "succeeded": "完成", "failed": "失败", "cancelled": "已取消"}
_COLORS = {"running": "#e6a15c", "stopping": "#e6a15c", "succeeded": "green", "failed": "red", "cancelled": "yellow"}
_PERMISSIONS = {"read-only": "只读", "workspace-write": "工作区可写", "danger-full-access": "危险·不限制"}
_POLICIES = {"ask": "询问", "never": "不询问"}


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


def _duration(seconds):
    seconds = int(seconds) if isinstance(seconds, (int, float)) and math.isfinite(seconds) and seconds >= 0 else 0
    minutes, remainder = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes}m"
    return f"{minutes}m{remainder}s" if minutes else f"{remainder}s"


def _occupancy(state, maximum, is_bar):
    usage = None if state.is_child else _usage(state)
    if type(maximum) is not int or not 1 <= maximum <= MAX_CONTEXT:
        used = format_tokens(usage["input_tokens"]) if usage is not None else "—"
        return Text(f"窗口未声明 · 用量 {used}", style="dim")
    result = Text(f"窗口 {format_tokens(maximum)}(声明) · ", style="dim")
    if usage is None:
        result.append("用量 —")
        return result
    used = usage["input_tokens"]
    percent = used * 100 // maximum
    color = "green" if percent < 50 else "magenta" if percent < 70 else "yellow" if percent < 90 else "red"
    if is_bar:
        filled = min(10, used * 10 // maximum)
        result.append("█" * filled + "░" * (10 - filled) + " ", style=color)
    result.append(f"{min(percent, 100)}% · {format_tokens(used)}/{format_tokens(maximum)}", style=color)
    if used > maximum:
        result.append(" 超限", style="bold red")
    return result


def _context(state):
    identity = _single_line(state.session_id or "新对话")[:12]
    return ("子·只读 " if state.is_child else "根 ") + identity


def _pending(state):
    return len(state.approvals) + len(getattr(state, "questions", {}))


def _turn_seconds(state):
    frames = [event for event in state.events if event.get("session_id") == state.session_id]
    if not frames:
        return None
    turn = frames[-1].get("turn_id")
    elapsed = [event["elapsed_ms"] for event in frames if event.get("turn_id") == turn
               and type(event.get("elapsed_ms")) in {int, float} and event["elapsed_ms"] >= 0]
    return max(elapsed) / 1000 if elapsed else None


def _counts(state):
    if state.is_history:
        return ""
    jobs = sum(item.get("status") in {"queued", "running", "stopping"} for item in state.jobs.values())
    agents = sum(bool(item.get("depth")) for item in state.agents.values())
    return " · ".join(label for count, label in ((jobs, f"任务{jobs}"), (agents, f"Agents{agents}")) if count)


def _line(state, info, uptime_s, stage):
    model = "未选择执行模型" if state.is_history else _single_line(info.get("model") or "未选择执行模型")
    provider = _single_line(info.get("provider") or "") if stage < 5 and not state.is_history else ""
    effort = _single_line(info.get("effort") or "") if stage < 4 and not state.is_history else ""
    result = Text("[" + (provider + " / " if provider else "") + model + (" · " + effort if effort else "") + "]", style="cyan")
    if not state.is_history:
        result.append(" ")
        result.append_text(_occupancy(state, info.get("max_context"), stage == 0))
    result.append(" | " + _context(state), style="dim")
    permission = "只读" if state.is_history or state.is_child else _PERMISSIONS.get(info.get("permission_mode"), "权限未提供")
    policy = _POLICIES.get(info.get("approval_policy"))
    result.append(" · " + permission + ("+" + policy if policy else ""), style="red" if "危险" in permission else "dim")
    state_name = "只读历史" if state.is_history else _STATES.get(state.turn_state, "状态未知")
    result.append(" | " + state_name, style=_COLORS.get(state.turn_state, "dim"))
    if _pending(state):
        result.append(f" · 待答{_pending(state)}", style="bold cyan")
    if stage < 3 and (counts := _counts(state)):
        result.append(" · " + counts, style="dim")
    if stage < 2:
        result.append(" · 应用 " + _duration(uptime_s), style="dim")
        if (turn_seconds := _turn_seconds(state)) is not None:
            result.append(" · 轮次 " + _duration(turn_seconds), style="dim")
    return result


def build_statusline(state, model_info, width, uptime_s=0) -> Text:
    width = max(0, int(width))
    if width == 0:
        return Text()
    info = model_info if isinstance(model_info, Mapping) else {}
    for stage in range(6):
        line = _line(state, info, uptime_s, stage)
        if cell_len(line.plain) <= width:
            return line
    if width < 20:
        result = Text("尺寸不足", style="yellow")
        result.truncate(width, overflow="ellipsis")
        return result
    markers = (" 危险" if info.get("permission_mode") == "danger-full-access" and not state.is_history and not state.is_child else "")
    markers += f" 待答{_pending(state)}" if _pending(state) else ""
    identity = "未选择执行模型" if state.is_history else _single_line(info.get("model") or "未选择执行模型")
    model = Text(identity, style="cyan")
    model.truncate(max(1, width - cell_len(markers)), overflow="ellipsis")
    model.append(markers, style="bold red" if "危险" in markers else "bold cyan")
    return model
