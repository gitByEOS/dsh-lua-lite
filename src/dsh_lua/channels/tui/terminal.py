"""原生非全屏编辑底带与串行追加打印，不接管鼠标和回滚。"""

import asyncio
import io
import os

from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.application.current import get_app_session, set_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.input.base import Input
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import Float, FloatContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.processors import BeforeInput
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.shortcuts import print_formatted_text
from rich.console import Console
from rich.text import Text

from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.content import safe_text


def terminal_colors():
    """没声明真彩色就发 256 色。38;2 的参数 2 在这种终端上是暗色，字会变灰。"""
    if os.environ.get("NO_COLOR"):
        return ColorDepth.DEPTH_1_BIT, None
    forced = os.environ.get("PROMPT_TOOLKIT_COLOR_DEPTH")
    named = {
        ColorDepth.DEPTH_24_BIT.value: (ColorDepth.DEPTH_24_BIT, "truecolor"),
        ColorDepth.DEPTH_8_BIT.value: (ColorDepth.DEPTH_8_BIT, "256"),
        ColorDepth.DEPTH_4_BIT.value: (ColorDepth.DEPTH_4_BIT, "standard"),
        ColorDepth.DEPTH_1_BIT.value: (ColorDepth.DEPTH_1_BIT, None),
    }
    if forced in named:
        return named[forced]
    term = os.environ.get("TERM", "")
    if not term or "dumb" in term:
        return ColorDepth.DEPTH_1_BIT, None
    if term in {"linux", "eterm-color"}:
        return ColorDepth.DEPTH_4_BIT, "standard"
    colorterm = os.environ.get("COLORTERM", "")
    truecolor = colorterm in {"truecolor", "24bit"}
    if os.environ.get("TMUX") and not os.environ.get("CLAUDE_CODE_TMUX_TRUECOLOR"):
        truecolor = False
    if truecolor:
        return ColorDepth.DEPTH_24_BIT, "truecolor"
    return ColorDepth.DEPTH_8_BIT, "256"


def _band_row(preferred, required=0):
    """行高可以缩到 0，输入至少留 1 行。避免装不下时整屏换成 Window too small。"""
    size = max(required, preferred)
    return Dimension(min=required, max=size, preferred=size)


class _Prompt:
    """输入提示与 Claude 一样用 >。"""

    def __call__(self):
        return [("fg:" + theme.TEXT, "> ")]

    def __repr__(self):
        return "> "


def formatted(text, width):
    stream = io.StringIO()
    width = max(1, width)
    if isinstance(text, Text) and text.plain.startswith("> "):
        text = text.copy()
        gap = width - text.cell_len
        if gap > 0:
            text.append(" " * gap, style="on " + theme.USER_BAR)
    console = Console(file=stream, width=width, force_terminal=True, color_system=terminal_colors()[1], highlight=False)
    console.print(text if isinstance(text, Text) else Text(safe_text(text)), end="", soft_wrap=False)
    return ANSI(stream.getvalue())


class InlineInput(Input):
    """只打印内容时仍保留原生raw输入，避免临时cooked模式把按键回显进正文。"""

    def __init__(self, source):
        self.source = source

    def fileno(self):
        return self.source.fileno()

    def typeahead_hash(self):
        return self.source.typeahead_hash()

    def read_keys(self):
        return self.source.read_keys()

    def flush_keys(self):
        return self.source.flush_keys()

    def flush(self):
        return self.source.flush()

    @property
    def closed(self):
        return self.source.closed

    def raw_mode(self):
        return self.source.raw_mode()

    def cooked_mode(self):
        return self.source.raw_mode()

    def attach(self, callback):
        return self.source.attach(callback)

    def detach(self):
        return self.source.detach()

    def close(self):
        self.source.close()


class TerminalBand:
    def __init__(self, get_panel, get_status, get_hint, on_key, on_change, *, input=None, output=None, height=16,
                 panel_open=None, panel_rows=None):
        self._get_panel, self._get_status, self._get_hint = get_panel, get_status, get_hint
        self._on_key, self._on_change = on_key, on_change
        self._panel_open = panel_open if panel_open is not None else (lambda: True)
        self._panel_rows = panel_rows
        self._height = height
        self.output = output or get_app_session().output
        self._printing = asyncio.Lock()
        self.buffer = Buffer(multiline=True, on_text_changed=lambda buffer: self._on_change())
        self.input_control = BufferControl(buffer=self.buffer, input_processors=[BeforeInput(_Prompt())], focus_on_click=False)
        panel = Window(FormattedTextControl(self._panel), height=lambda: _band_row(self.content_height), wrap_lines=False)
        top_rule = Window(FormattedTextControl(self._rule), height=lambda: _band_row(int(self.height >= 5)), wrap_lines=False)
        prompt = Window(self.input_control, height=lambda: _band_row(self.input_height, required=1), wrap_lines=True, dont_extend_height=True)
        bottom_rule = Window(FormattedTextControl(self._rule), height=lambda: _band_row(int(self.height >= 5)), wrap_lines=False)
        hint = Window(FormattedTextControl(self._hint_line),
                      height=lambda: _band_row(self._hint_rows()), wrap_lines=False)
        model = Window(FormattedTextControl(lambda: formatted(self._status_pieces()[0], self.width)),
                       height=lambda: _band_row(self._status_rows()[0]), wrap_lines=False)
        permission = Window(FormattedTextControl(lambda: formatted(self._status_pieces()[1], self.width)),
                            height=lambda: _band_row(self._status_rows()[1]), wrap_lines=False)
        # 两条同色横线只夹输入，模型行与权限行都在底部横线之下。
        content = HSplit([panel, top_rule, prompt, bottom_rule, hint, model, permission], height=lambda: self.used_height)
        # 非全屏根用原生Window约束高度，避免HSplit把整屏空白计入画布。
        root = FloatContainer(Window(height=lambda: _band_row(self.used_height, required=1), dont_extend_height=True),
                              [Float(content, top=0, left=0, width=lambda: self.width, height=lambda: self.used_height)])
        self.application = Application(layout=Layout(root, focused_element=self.input_control),
                                       input=InlineInput(input or get_app_session().input), output=self.output,
                                       key_bindings=self._bindings(), full_screen=False, mouse_support=False,
                                       erase_when_done=True, min_redraw_interval=.03,
                                       terminal_size_polling_interval=None,
                                       color_depth=terminal_colors()[0])
        self.application.ttimeoutlen = .05

    @property
    def width(self):
        return max(1, self.output.get_size().columns)

    @property
    def height(self):
        return max(1, min(self._height, self.output.get_size().rows))

    @property
    def input_height(self):
        """单行草稿只占一行。折行宽度含开头的 >，和底带实际折行一致，最多三行。"""
        width = max(1, self.width)
        rows = 0
        for index, line in enumerate(self.buffer.text.split("\n")):
            cells = Text(line).cell_len + (2 if index == 0 else 0)
            rows += max(1, (max(cells, 1) + width - 1) // width)
        return min(3, rows)

    def _status_pieces(self):
        text = self._get_status(self.width)
        if not isinstance(text, Text):
            text = Text(safe_text(text) if text else "")
        cut = text.plain.find("\n")
        if cut < 0:
            return text, Text()
        return text[:cut], text[cut + 1:]

    def _status_rows(self):
        if self.height < 2:
            return 0, 0
        model, footer = self._status_pieces()
        return int(bool(model.plain)), int(bool(footer.plain))

    def _hint_rows(self):
        if self.height < 4:
            return 0
        return 1 if self._get_hint() else 0

    def _chrome_height(self):
        model_rows, footer_rows = self._status_rows()
        return self.input_height + 2 * int(self.height >= 5) + self._hint_rows() + model_rows + footer_rows

    @property
    def content_height(self):
        """没有内容时上面不留空行。有内容时只占实际行数，不超过上界剩下的行。"""
        if not self._panel_open():
            return 0
        room = max(0, self.height - self._chrome_height())
        if room == 0 or self._panel_rows is None:
            return room
        wanted = self._panel_rows(self.width, room)
        if not isinstance(wanted, int) or wanted < 1:
            return 0
        return min(room, wanted)

    @property
    def used_height(self):
        return max(1, self._chrome_height() + self.content_height)

    def _rule(self):
        """横线少画一列。画满终端宽度时，自动换行会把底带多顶出一行。"""
        return [("fg:" + theme.INPUT_RULE, "─" * max(0, self.width - 1))]

    def _hint_line(self):
        hint = self._get_hint()
        if not hint:
            return []
        text = Text(hint)
        text.truncate(max(1, self.width), overflow="ellipsis")
        return [("fg:" + theme.MUTED, text.plain)]

    def _panel(self):
        text = self._get_panel(self.width, self.content_height)
        console = Console(width=self.width, force_terminal=True, color_system="truecolor")
        rows = text.wrap(console, self.width) if isinstance(text, Text) else Text(safe_text(text)).wrap(console, self.width)
        visible = Text("\n").join(rows[:self.content_height])
        return formatted(visible, self.width)

    def _bindings(self):
        bindings = KeyBindings()
        keys = {"enter": "enter", "c-j": "c-j", "escape": "escape", "c-c": "c-c", "c-q": "c-q",
                "up": "up", "down": "down", "tab": "tab", "s-tab": "s-tab", " ": "space", "pageup": "pageup", "pagedown": "pagedown",
                "c-l": "c-l", "c-n": "c-n", "c-r": "c-r", "c-p": "up"}
        for sequence, name in keys.items():
            def handle(event, name=name):
                if not self._on_key(name):
                    if name == "space":
                        self.buffer.insert_text(" ")
                    elif name in {"up", "down"}:
                        self.buffer.cursor_up() if name == "up" else self.buffer.cursor_down()
                self.invalidate()
            bindings.add(sequence, eager=True)(handle)
        @bindings.add(Keys.BracketedPaste, eager=True)
        def paste(event):
            self.buffer.insert_text(safe_text(event.data))
        return bindings

    def invalidate(self):
        self.application.invalidate()

    async def run(self):
        with patch_stdout(raw=True):
            return await self.application.run_async(handle_sigint=False)

    async def print_above(self, text):
        async with self._printing:
            def emit():
                print_formatted_text(formatted(text, self.width), output=self.output, end="\r\n\r\n",
                                     color_depth=terminal_colors()[0])
            if self.application.is_running and not self.application.is_done:
                with set_app(self.application):
                    await run_in_terminal(emit, render_cli_done=False)
            else:
                emit()
