"""原生非全屏编辑底带与串行追加打印，不接管鼠标和回滚。"""

import asyncio
import io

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
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.shortcuts import print_formatted_text
from rich.console import Console
from rich.text import Text

from dsh_lua.channels.tui.content import safe_text


def formatted(text, width):
    stream = io.StringIO()
    console = Console(file=stream, width=max(1, width), force_terminal=True, color_system="truecolor", highlight=False)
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
    def __init__(self, get_panel, get_status, get_hint, on_key, on_change, *, input=None, output=None, height=16):
        self._get_panel, self._get_status, self._get_hint = get_panel, get_status, get_hint
        self._on_key, self._on_change = on_key, on_change
        self._height = height
        self.output = output or get_app_session().output
        self._printing = asyncio.Lock()
        self.buffer = Buffer(multiline=True, on_text_changed=lambda buffer: self._on_change())
        self.input_control = BufferControl(buffer=self.buffer, input_processors=[BeforeInput("❯ ")], focus_on_click=False)
        panel = Window(FormattedTextControl(self._panel), height=lambda: self.content_height, wrap_lines=False)
        rule = Window(FormattedTextControl(lambda: [("fg:#585858", "─" * self.width)]), height=lambda: int(self.height >= 5))
        prompt = Window(self.input_control, height=lambda: self.input_height, wrap_lines=True, dont_extend_height=True)
        hint = Window(FormattedTextControl(lambda: [("fg:#858585", self._get_hint())]), height=lambda: int(self.height >= 4))
        status = Window(FormattedTextControl(lambda: formatted(self._get_status(self.width), self.width)), height=lambda: int(self.height >= 2))
        content = HSplit([panel, rule, prompt, hint, status], height=lambda: self.height)
        # 非全屏根用原生Window约束高度，避免HSplit把整屏空白计入画布。
        root = FloatContainer(Window(height=lambda: Dimension.exact(self.height), dont_extend_height=True),
                              [Float(content, top=0, left=0, width=lambda: self.width, height=lambda: self.height)])
        self.application = Application(layout=Layout(root, focused_element=self.input_control),
                                       input=InlineInput(input or get_app_session().input), output=self.output,
                                       key_bindings=self._bindings(), full_screen=False, mouse_support=False,
                                       erase_when_done=True, min_redraw_interval=.03)
        self.application.ttimeoutlen = .05

    @property
    def width(self):
        return max(1, self.output.get_size().columns)

    @property
    def height(self):
        return max(1, min(self._height, self.output.get_size().rows))

    @property
    def input_height(self):
        return min(3, max(1, self.height - 3))

    @property
    def content_height(self):
        reserved = self.input_height + int(self.height >= 5) + int(self.height >= 4) + int(self.height >= 2)
        return max(0, self.height - reserved)

    def _panel(self):
        text = self._get_panel(self.width, self.content_height)
        console = Console(width=self.width, force_terminal=True, color_system="truecolor")
        rows = text.wrap(console, self.width) if isinstance(text, Text) else Text(safe_text(text)).wrap(console, self.width)
        visible = Text("\n").join(rows[:self.content_height])
        return formatted(visible, self.width)

    def _bindings(self):
        bindings = KeyBindings()
        keys = {"enter": "enter", "c-j": "c-j", "escape": "escape", "c-c": "c-c", "c-q": "c-q",
                "up": "up", "down": "down", "tab": "tab", " ": "space", "pageup": "pageup", "pagedown": "pagedown",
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
                print_formatted_text(formatted(text, self.width), output=self.output, end="\r\n\r\n")
            if self.application.is_running and not self.application.is_done:
                with set_app(self.application):
                    await run_in_terminal(emit, render_cli_done=False)
            else:
                emit()
