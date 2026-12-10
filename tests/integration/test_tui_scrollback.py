"""真实PTY与终端屏幕模型验证主屏幕回滚，不伪称宿主鼠标菜单已验。"""

import asyncio
import codecs
from contextlib import asynccontextmanager
import errno
from functools import wraps
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import pty
import re
import signal
import struct
import termios
import fcntl

import pytest
import pyte


_SPEC = spec_from_file_location("scrollback_gateway", Path(__file__).with_name("test_cli.py"))
helpers = module_from_spec(_SPEC)
_SPEC.loader.exec_module(helpers)
_SUPPORT = spec_from_file_location("inline_support", Path(__file__).parents[1] / "tui_support.py")
support = module_from_spec(_SUPPORT)
_SUPPORT.loader.exec_module(support)
_STYLE = spec_from_file_location("tui_style", Path(__file__).parents[1] / "tui_style.py")
style = module_from_spec(_STYLE)
_STYLE.loader.exec_module(style)
installed = support.installed


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 45))
    return run


class Terminal:
    def __init__(self, master, slave, process):
        self.master, self.slave, self.process = master, slave, process
        self.captured = bytearray()
        self.screen = pyte.HistoryScreen(100, 30, history=10000)
        self.stream = pyte.Stream(self.screen)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.original = termios.tcgetattr(slave)
        self._cpr_pending = b""

    async def read(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return
        if not data:
            return
        self.captured.extend(data)
        # PTK使用CPR确认原生非全屏光标位置，测试终端按模型实际位置答复。
        parts = re.split(b"(\x1b\\[6n)", self._cpr_pending + data)
        self._cpr_pending = b""
        for part in parts:
            if part == b"\x1b[6n":
                os.write(self.master, f"\x1b[{self.screen.cursor.y + 1};{self.screen.cursor.x + 1}R".encode())
            else:
                self.stream.feed(self.decoder.decode(part))

    async def until(self, predicate):
        try:
            async with asyncio.timeout(15):
                while not predicate():
                    await self.read()
                    await asyncio.sleep(.01)
        except TimeoutError:
            raise AssertionError("终端未达到预期\n可见：" + self.visible + "\n回滚：" + self.history +
                                 "\n末尾字节：" + repr(bytes(self.captured[-3000:]))) from None
        await self.read()

    def send(self, text):
        os.write(self.master, text.encode() if isinstance(text, str) else text)

    def grid(self):
        return style.capture(self.screen)

    async def freeze(self):
        previous = None
        try:
            async with asyncio.timeout(15):
                while True:
                    await self.read()
                    current = self.grid()
                    if previous is not None and style.mask_status(current) == style.mask_status(previous):
                        return current
                    previous = current
                    await asyncio.sleep(.01)
        except TimeoutError:
            raise AssertionError("画面未稳定\n" + self.visible) from None

    @property
    def history(self):
        lines = []
        for line in self.screen.history.top:
            lines.append("".join(cell.data for _, cell in sorted(line.items())))
        return "\n".join(lines)

    @property
    def visible(self):
        return "\n".join("".join(self.screen.buffer[row][column].data for column in range(self.screen.columns))
                         for row in range(self.screen.lines))

    def assert_restored(self):
        actual = termios.tcgetattr(self.slave)
        expected = list(self.original)
        # Darwin内核在规范模式重开时置PENDIN，不是应用持有的输入模式。
        actual[3] &= ~getattr(termios, "PENDIN", 0)
        expected[3] &= ~getattr(termios, "PENDIN", 0)
        assert actual == expected

    async def quit(self):
        self.send("/quit\r")
        await self.until(lambda: self.process.returncode is not None)
        assert await self.process.wait() == 0
        self.assert_restored()


@asynccontextmanager
async def terminal(tmp_path, reply=None):
    executable = os.environ.get("DSH_LUA_TUI_EXECUTABLE")
    assert executable and Path(executable).is_file(), "请显式指定已安装的TUI命令"
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    guard = tmp_path / "guard"
    guard.mkdir(exist_ok=True)
    (guard / "sitecustomize.py").write_text(
        "import sys\nclass DenyTextual:\n def find_spec(self,name,*args):\n"
        "  if name=='textual' or name.startswith('textual.') or name.startswith('dsh_lua.channels.cli'):\n"
        "   raise RuntimeError('禁止全屏框架或CLI渠道导入')\n"
        "sys.meta_path.insert(0,DenyTextual())\n", encoding="utf-8")
    async def default_reply(writer):
        await helpers.send(writer, helpers.complete("真正提交正文独有标记"))
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    original = termios.tcgetattr(slave)
    os.set_blocking(master, False)
    process = None
    async with helpers.endpoint(reply or default_reply) as (url, requests):
        env = {key: value for key, value in os.environ.items() if key not in {
            "DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_LUA_HOME", "PYTHONPATH", "NO_COLOR"}}
        env.update(DSH_BASE_URL=url.removesuffix("/v1/responses"), MODEL="回滚验收模型", DSH_LUA_HOME=str(tmp_path / "home"),
                   PYTHONPATH=str(guard), TERM="xterm-256color")
        try:
            process = await asyncio.create_subprocess_exec(executable, "--workspace", str(workspace),
                stdin=slave, stdout=slave, stderr=slave, env=env)
            view = Terminal(master, slave, process)
            view.original = original
            await view.until(lambda: "选择模型" in view.visible)
            yield view, requests
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
            if process is not None:
                (tmp_path / "terminal-output.bin").write_bytes(view.captured)
                (tmp_path / "terminal-screen.txt").write_text(view.visible + "\n回滚：\n" + view.history)
            os.close(master)
            os.close(slave)


async def enter_chat(view):
    view.send(b"\r")
    await view.until(lambda: "] · " in view.visible)


def _paint(grid, char):
    return [cell for row in grid for cell in row if cell[0] == char]


@bounded
async def test_ac_ui_147(tmp_path):
    async def reply(writer):
        await helpers.send(writer, helpers.complete("样式色回复"))
    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        idle = await view.freeze()
        rule = style.rule_index(idle)
        assert rule is not None
        assert {cell[1] for cell in idle[rule] if cell[0] == "─"} == {"585858"}
        assert _paint(idle, ">")[0][1] == "dddddd"
        assert style.diff(idle, idle) == []
        view.send("样式色\r")
        await view.until(lambda: "⏺ 样式色回复" in view.visible + view.history and "运行" not in view.visible)
        painted = await view.freeze()
        assert "你" not in view.visible and "助手" not in view.visible
        user = [cell for row in painted for cell in row if cell[0] == ">" and cell[2] == "373737"]
        assert user and user[0][1] == "858585"
        bullet = _paint(painted, "⏺")
        assert bullet and bullet[0][1] == "dddddd"
        assert style.diff(painted, painted) == []
        moved = style.diff(idle, painted)
        assert any(run["changes"].get("bg", (None, None))[1] == "373737" for run in moved)
        assert all("─" not in run["text"] or "fg" not in run["changes"] for run in moved)
        await view.quit()


@bounded
async def test_ac_ui_148(tmp_path):
    async def reply(writer):
        await helpers.send(writer, helpers.complete("用时回复"))
    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send("看用时\r")
        await view.until(lambda: "✻ Worked for" in view.visible + view.history and "运行" not in view.visible)
        painted = await view.freeze()
        row = next(row for row in painted if any(cell[0] == "✻" for cell in row))
        text = "".join(cell[0] for cell in row)
        assert text.startswith("✻ Worked for") and "[" not in text
        assert next(cell[1] for cell in row if cell[0] == "✻") == "858585"
        await view.quit()


@bounded
async def test_ac_ui_150(tmp_path):
    seen = []

    async def reply(writer):
        seen.append(1)
        if len(seen) == 1:
            call = {"type": "function_call", "call_id": "diff-tui", "name": "bash",
                    "arguments": json.dumps({"command": "printf 'diff --git a/f b/f\\n--- a/f\\n+++ b/f\\n@@ -1 +1 @@\\n-old\\n+new\\n'"})}
            await helpers.send(writer, helpers.complete(output=[call]))
            return
        await helpers.send(writer, helpers.complete("diff结束"))

    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send("看差异\r")
        await view.until(lambda: "diff结束" in view.visible + view.history and "运行" not in view.visible)
        painted = await view.freeze()
        gutter = _paint(painted, "⎿")
        assert gutter and gutter[0][1] == "858585"
        assert _paint(painted, "+") and _paint(painted, "-")
        assert all(cell[2] not in {"225c2b", "5f0000", "7a1d1d", "7a2936"} for cell in _paint(painted, "+") + _paint(painted, "-"))
        assert "Exit code" in view.visible + view.history
        await view.quit()


@bounded
async def test_ac_ui_123(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        await view.quit()
        assert not re.search(rb"\x1b\[\?(?:47|1047|1049)h", view.captured)


@bounded
async def test_ac_ui_124(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        view.send(b"\x1b[<64;20;4M\x1b[<0;20;4M\x1b[<0;21;4m")
        await asyncio.sleep(.1)
        await view.read()
        assert requests == []
        await view.quit()
        assert not re.search(rb"\x1b\[\?(?:1000|1001|1002|1003|1005|1006|1015)h", view.captured)


@bounded
async def test_ac_ui_125(tmp_path):
    async with support.interface(tmp_path, lambda request: None) as (app, pipe, controller):
        state = controller.state
        state.select("printed-root")
        for seq in (3, 1, 2, 3, 1):
            state.apply({"kind": "assistant", "session_id": "printed-root", "turn_id": "turn", "seq": seq, "text": "唯一正文" + str(seq)})
        await app.printer.drain()
        assert len(app.printed) == 3
        state.select("other-root")
        state.select("printed-root")
        for seq in (1, 2, 3):
            state.apply({"kind": "assistant", "session_id": "printed-root", "turn_id": "turn", "seq": seq, "text": "唯一正文" + str(seq)})
        await app.printer.drain()
        assert len(app.printed) == 3
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        view.send("再提交一次\r")
        await view.until(lambda: "⏺ 真正提交正文独有标记" in view.visible + view.history)
        await view.quit()
        assert (view.visible + view.history).count("⏺ 真正提交正文独有标记") == 1


@bounded
async def test_ac_ui_133(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        for index in range(15):
            view.send(f"回滚连续续聊{index}\r")
            await view.until(lambda: len(requests) > index and
                             (view.visible + view.history).count("⏺ 真正提交正文独有标记") >= index + 1)
        await view.until(lambda: "运行" not in view.visible.split("| ")[-1])
        assert "回滚连续续聊0" in view.history
        await view.quit()
        assert (view.visible + view.history).count("⏺ 真正提交正文独有标记") == 15


@bounded
async def test_ac_ui_126(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    async def reply(writer):
        await helpers.send(writer, helpers.chunk("尚未提交预览独有标记"))
        entered.set()
        await release.wait()
        await helpers.send(writer, helpers.complete("尚未提交预览独有标记，真正提交正文独有标记"))
    try:
        async with terminal(tmp_path, reply) as (view, requests):
            await enter_chat(view)
            view.send("打印用户原文\r")
            await view.until(lambda: entered.is_set() and "尚未提交预览独有标记" in view.visible)
            for _ in range(5):
                await asyncio.sleep(.25)
                await view.read()
            assert "尚未提交预览独有标记" not in view.history
            release.set()
            await view.until(lambda: "⏺ 尚未提交预览独有标记，真正提交正文独有标记" in view.visible + view.history)
            await view.quit()
            text = view.visible + view.history
            assert text.count("⏺ 尚未提交预览独有标记，真正提交正文独有标记") == 1
            assert "助手预览" not in text
    finally:
        release.set()


@bounded
async def test_ac_ui_127(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        before = view.history
        for _ in range(3):
            view.send("/help\r")
            await view.until(lambda: "命令帮助" in view.visible)
            view.send(b"\x1b")
            await asyncio.sleep(.15)
            await view.read()
        assert view.history == before
        await view.quit()
        assert "命令帮助" not in view.history


@pytest.mark.parametrize("width,height", [(100, 30), (40, 12), (20, 7), (8, 3)])
@bounded
async def test_ac_ui_128(tmp_path, width, height):
    async with support.interface(tmp_path, size=(width, height)) as (app, pipe, controller):
        support.draft(app, "中文草稿\n第二行")
        assert app.band.height == min(16, height)
        assert app.band.buffer.text == "中文草稿\n第二行"
        app.band.invalidate()
        assert app.printed == ()


@bounded
async def test_ac_ui_129(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        view.send(b"\x03")
        await view.until(lambda: "没有运行中的对话" in view.visible)
        assert view.process.returncode is None and b"\x1b]52" not in view.captured
        view.send(b"\x1b")
        await view.until(lambda: view.process.returncode is not None)
        assert await view.process.wait() == 0
        view.assert_restored()
    entered, release = asyncio.Event(), asyncio.Event()
    async def model(request):
        entered.set()
        await release.wait()
        yield "不应继续"
    try:
        async with support.interface(tmp_path, model) as (app, pipe, controller):
            await support.send(app, "取消当前轮")
            await entered.wait()
            support.draft(app, "取消仍保留草稿")
            await support.press(pipe, "\x03")
            await support.reached(lambda: controller.state.turn_state == "cancelled")
            assert app.band.buffer.text == "取消仍保留草稿"
            assert app._view_state == "ready"
            assert not hasattr(app, "copy_to_clipboard")
    finally:
        release.set()


@pytest.mark.parametrize("by_signal", [False, True])
@bounded
async def test_ac_ui_130(tmp_path, by_signal):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        view.send("提交回滚正文\r")
        await view.until(lambda: "⏺ 真正提交正文独有标记" in view.visible + view.history)
        if by_signal:
            view.process.send_signal(signal.SIGTERM)
            await view.until(lambda: view.process.returncode is not None)
            assert await view.process.wait() == 0
            view.assert_restored()
        else:
            await view.quit()
        assert "真正提交正文独有标记" in view.visible + view.history


@bounded
async def test_ac_ui_131(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        view.send("无全屏框架路径\r")
        await view.until(lambda: len(requests) == 1 and "⏺ 真正提交正文独有标记" in view.visible + view.history)
        await view.quit()
        assert "禁止全屏框架".encode() not in view.captured


@bounded
async def test_ac_ui_132(tmp_path):
    async with terminal(tmp_path) as (view, requests):
        await enter_chat(view)
        await view.quit()
        assert not re.search(rb"\x1b\[[0-9;]*[ST]", view.captured)
        assert b"\x1b[3J" not in view.captured
