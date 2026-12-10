"""执行前模型选择底带。只有选中 refresh 才重新请求模型名单。"""

import asyncio

from rich.text import Text

from dsh_lua import ApplicationError
from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.startup import ModelChoice, resolve_api_key
from dsh_lua.channels.tui.statusline import format_tokens
from dsh_lua.channels.tui.terminal import TerminalBand


def _matches(needle, text):
    characters = iter(text.casefold())
    return all(character in characters for character in needle.casefold())


class StartupApp:
    def __init__(self, choices, model_hint=None, *, input=None, output=None, on_refresh=None):
        self.choices = tuple(choices)
        self.filtered_choices = list(self.choices)
        self.on_refresh = on_refresh
        self.model_hint = model_hint
        matches = [index for index, item in enumerate(self.choices) if item.model == model_hint or item.id == model_hint]
        self.selected = matches[0] if matches else 0
        self.notice = "模型意向未匹配，请明确选择连接" if model_hint and not matches else ""
        self.return_value: ModelChoice | None = None
        self.exit_status = 0
        self._state = "selecting"
        self.ready = asyncio.Event()
        self.band = TerminalBand(self._get_panel, self._get_status, self._get_hint,
                                 self._on_key, self._on_change, input=input, output=output)
        self.band.application.pre_run_callables.append(self.ready.set)

    async def run_async(self) -> ModelChoice | None:
        if self._state == "finished":
            return self.return_value
        self.return_value = await self.band.run()
        return self.return_value

    def _on_change(self):
        needle = self.band.buffer.text.strip()
        self.filtered_choices = [item for item in self.choices if _matches(needle, " ".join((item.id, item.label, item.provider, item.model, item.effort or "")))]
        self.selected = 0
        self.notice = "无匹配模型，请修改筛选或 Esc 退出" if not self._visible() else ""
        self.band.invalidate()

    def _on_key(self, name):
        if name in {"enter", "c-j"}:
            self.action_confirm()
        elif name in {"escape", "c-q"}:
            self.action_quit()
        elif name == "c-c":
            self.notice = "当前没有运行中的对话；按 Esc 退出选择"
            self.band.invalidate()
        elif name in {"up", "down", "c-n", "tab", "pageup", "pagedown"}:
            offset = -1 if name in {"up", "pageup"} else 1
            if name in {"pageup", "pagedown"}:
                offset *= max(1, self.band.content_height - 2)
            self.action_move(offset)
        else:
            return False
        return True

    def _visible(self):
        rows = list(self.filtered_choices)
        needle = self.band.buffer.text.strip()
        if self.on_refresh and _matches(needle, "refresh"):
            return [*rows, None]
        return rows

    def action_move(self, offset):
        rows = self._visible()
        if rows:
            self.selected = (self.selected + offset) % len(rows)
        self.band.invalidate()

    def _get_panel(self, width, height):
        result = Text()
        if height <= 0:
            return result
        title = Text("选择模型", style="bold")
        title.truncate(max(1, width), overflow="ellipsis")
        result.append_text(title)
        result.append("\n")
        if height == 1:
            return result
        rows = self._visible()
        visible = max(0, height - 2)
        start = max(0, self.selected - visible + 1)
        for index, item in enumerate(rows[start:start + visible], start):
            if item is None:
                name = "refresh"
            else:
                name = item.model if item.max_context is None else f"{item.model}[{format_tokens(item.max_context)}]"
            row = Text(f"{'›' if index == self.selected else ' '} {name}",
                       style=theme.HIGHLIGHT if index == self.selected else "white")
            row.truncate(max(1, width), overflow="ellipsis")
            result.append_text(row)
            result.append("\n")
        if not rows:
            empty = Text("无匹配模型", style="yellow")
            empty.truncate(max(1, width), overflow="ellipsis")
            result.append_text(empty)
        return result

    def _get_status(self, width):
        result = Text(f"匹配 {len(self.filtered_choices)} / {len(self.choices)}", style="dim")
        if self.notice:
            result.append(f" · {self.notice}", style="yellow")
        result.truncate(max(1, width), overflow="ellipsis")
        return result

    def _get_hint(self):
        extra = " · 选中 refresh 才重新请求" if self.on_refresh else ""
        return "输入模型、连接名称或 ID 筛选 · ↑/↓ 移动 · Tab 下一项 · Enter 确认 · Esc 退出" + extra

    def _run_refresh(self):
        try:
            choices = self.on_refresh()
        except Exception as error:
            self.notice = str(error) or "读不到模型列表"
        else:
            if not choices:
                self.notice = "模型列表为空"
            else:
                self.choices = tuple(choices)
                self._on_change()
                self.notice = f"已刷新 {len(self.choices)} 个模型"
        self.band.invalidate()

    def action_confirm(self):
        rows = self._visible()
        if rows and rows[self.selected] is None:
            self._run_refresh()
            return
        if self.band.width < 40 or self.band.height < 10:
            self.notice = "终端尺寸不足，请放大后确认"
        elif not rows:
            self.notice = "无匹配模型，请修改筛选或 Esc 退出"
        else:
            choice = rows[self.selected]
            try:
                resolve_api_key(choice)
            except ApplicationError as error:
                self.notice = f"凭据引用不存在，请设置 {choice.api_key_env} 后重试" if error.code == "missing_model_credential" else f"凭据格式无效，请修正 {choice.api_key_env} 后重试"
            else:
                self._finish(choice)
                return
        self.band.invalidate()

    def action_quit(self):
        self._finish(None)

    def _finish(self, result):
        if self._state == "finished":
            return
        self._state = "finished"
        self.return_value = result
        if self.band.application.is_running:
            self.band.application.exit(result=result)
