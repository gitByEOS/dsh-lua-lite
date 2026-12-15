"""非全屏底带的布局与退出边界，不替代终端人工鼠标验收。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

import pytest
from prompt_toolkit.data_structures import Size

from dsh_lua.channels.tui.screen import animation_frame

_SPEC = spec_from_file_location("band_support", Path(__file__).parents[1] / "tui_support.py")
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed, bounded = support.installed, support.bounded
_PTY = spec_from_file_location("band_pty", Path(__file__).with_name("test_tui_scrollback.py"))
pty_support = module_from_spec(_PTY)
_PTY.loader.exec_module(pty_support)


@bounded
async def test_ac_ui_006(tmp_path):
    async with pty_support.terminal(tmp_path) as (view, requests):
        await pty_support.enter_chat(view)
        view.send("实际独立入口\r")
        await view.until(lambda: "⏺ 真正提交正文独有标记" in view.visible + view.history)
        assert len(requests) == 1 and requests[0]["input"][-1]["content"] == "实际独立入口"
        await view.quit()


@bounded
async def test_ac_ui_018(tmp_path):
    async with support.interface(tmp_path) as (app, pipe, controller):
        support.draft(app, "中文原文\n换行保留")
        for width, height in ((40, 12), (8, 3), (100, 30)):
            app.band.output.size = Size(rows=height, columns=width)
            app.band.invalidate()
            assert app.band.height == min(16, height)
            assert app.band.buffer.text == "中文原文\n换行保留"


@bounded
async def test_ac_ui_021(tmp_path):
    async with pty_support.terminal(tmp_path) as (view, requests):
        await pty_support.enter_chat(view)
        await view.quit()
        view.assert_restored()


@bounded
async def test_ac_ui_026(tmp_path):
    import signal
    entered, release = asyncio.Event(), asyncio.Event()
    async def reply(writer):
        await pty_support.helpers.send(writer, pty_support.helpers.chunk("等待关闭"))
        entered.set()
        await release.wait()
    try:
        async with pty_support.terminal(tmp_path, reply) as (view, requests):
            await pty_support.enter_chat(view)
            view.send("信号关闭活轮\r")
            await view.until(lambda: entered.is_set())
            view.process.send_signal(signal.SIGTERM)
            await view.until(lambda: view.process.returncode is not None)
            assert await view.process.wait() == 0
            view.assert_restored()
    finally:
        release.set()


@bounded
async def test_ac_ui_028(tmp_path):
    source = """
import sys
class DenyUi:
 def find_spec(self,name,*args):
  if name=='prompt_toolkit' or name.startswith('prompt_toolkit.'):
   error=ModuleNotFoundError('缺少可选依赖'); error.name='prompt_toolkit'; raise error
sys.meta_path.insert(0,DenyUi())
import dsh_lua
import dsh_lua.channels.cli
from dsh_lua.channels.tui import _main, _parser
raise SystemExit(_main(_parser().parse_args(['--project','missing'])))
"""
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", source, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, stderr = await process.communicate()
    assert process.returncode == 2 and "dsh-lua[tui]".encode() in stderr and stdout == b""


@bounded
async def test_ac_ui_030(tmp_path):
    async with support.interface(tmp_path) as (app, pipe, controller):
        band = app.band
        assert not band.application.full_screen and not band.application.mouse_support()
        assert band.application.erase_when_done and band.height == 16
        assert band.content_height == 0 and band.used_height < band.height
        assert app.pop is None and "> " in str(band.input_control.input_processors)


@bounded
async def test_ac_ui_065(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    async def model(request):
        entered.set()
        await release.wait()
        yield "未被退出取消"
    try:
        async with support.interface(tmp_path, model) as (app, pipe, controller):
            await support.send(app, "保持活轮")
            await entered.wait()
            await support.send(app, "/quit")
            assert app.pop is None
            await support.reached(lambda: controller.state.mode == "closed")
            assert not release.is_set()
    finally:
        release.set()


@bounded
async def test_ac_ui_066(tmp_path):
    async with support.interface(tmp_path) as (app, pipe, controller):
        assert app.panel_text(100, 10).plain == ""
        assert app.hint_text() == ""
        assert app.status_text(100).cell_len <= 100 and app.printed == ()


@pytest.mark.parametrize("kind", ["help", "tasks", "agents", "history", "resume"])
@bounded
async def test_ac_ui_067(tmp_path, kind):
    async with support.interface(tmp_path) as (app, pipe, controller):
        await app.open_popup(kind)
        text = app.panel_text(100, app.band.content_height)
        assert text.plain.startswith("─ ")
        assert len(text.plain.splitlines()) <= app.band.content_height
        assert app.status_text(100).cell_len <= 100


@pytest.mark.parametrize("width,height", [(40, 12), (20, 7), (8, 3)])
@bounded
async def test_ac_ui_068(tmp_path, width, height):
    async with support.interface(tmp_path, size=(width, height)) as (app, pipe, controller):
        if width < 20 or height < 8:
            await app.open_popup("help")
            await support.press(pipe, "\r")
            assert app._view_state == "ready" and app.pop is not None and "尺寸不足" in app.hint_text()
            app.close_popup()
        await support.send(app, "/quit")
        await support.reached(lambda: app._view_state == "closed")
        assert app.status_text(width).cell_len <= width


def test_ac_ui_069():
    frames = [animation_frame(index * .22 + .001, "running")[0] for index in range(9)]
    assert frames == ["·", "✢", "✶", "✳", "✻", "✳", "✶", "✢", "·"]
    assert animation_frame(1, "waiting") == animation_frame(1000, "waiting")
    assert animation_frame(1, "succeeded") == animation_frame(1000, "succeeded")


@bounded
async def test_ac_ui_085(tmp_path):
    async def model(request):
        yield "真实模型已生效"
    model.request_options = {"model": "已确认模型", "provider": "已确认连接", "max_context": 128000, "effort": "high"}
    async with support.interface(tmp_path, model, permission_mode="workspace-write", approval_policy="ask") as (app, pipe, controller):
        line = app.status_text(200)
        assert "[已确认模型] · 128k" in line.plain and "已确认连接" not in line.plain
        assert "⏵⏵ accept edits on (shift+tab to cycle)" in line.plain
        assert any("af87ff" in str(span.style) for span in line.spans)


@bounded
async def test_ac_ui_153(tmp_path):
    async with support.interface(tmp_path, permission_mode="read-only") as (app, pipe, controller):
        await support.press(pipe, "\x1b[Z")
        await support.reached(lambda: "⏵⏵ accept edits on" in app.status_text(200).plain)
        assert controller.app._permission_mode == "workspace-write"
        assert controller.app._tools.permission_mode == "workspace-write"
        assert controller.app._shells.sandbox.permission_mode == "workspace-write"
        await support.press(pipe, "\t")
        assert controller.app._permission_mode == "workspace-write"
