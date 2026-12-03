"""非可编辑安装版入场：真实缓冲输入、回环网关与装配边界。"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError
import json
from pathlib import Path

from prompt_toolkit.input import create_pipe_input
import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.channels import tui
from dsh_lua.channels.tui.selector import StartupApp
from dsh_lua.channels.tui.startup import ModelChoice, load_choices
from dsh_lua.channels.tui.statusline import build_statusline
from importlib.util import module_from_spec, spec_from_file_location

_SUPPORT = spec_from_file_location("model_entry_support", Path(__file__).parents[1] / "tui_support.py")
support = module_from_spec(_SUPPORT)
_SUPPORT.loader.exec_module(support)
RecordingOutput, bounded, installed, press, reached = (getattr(support, name) for name in ("RecordingOutput", "bounded", "installed", "press", "reached"))


def candidate(identity="first", **values):
    return {"id": identity, "label": "连接" + identity, "provider": "网关" + identity,
            "base_url": "https://" + identity + ".invalid", "model": "same[128k]", **values}


def config(tmp_path, models):
    path = tmp_path / "models.json"
    path.write_text(json.dumps({"version": 1, "models": models}, ensure_ascii=False), encoding="utf-8")
    return path


def args_for(tmp_path, models):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    path = config(tmp_path, models)
    return tui._parser().parse_args(["--workspace", str(workspace), "--models-file", str(path)])


@asynccontextmanager
async def running_interface(app, pipe):
    running = asyncio.create_task(app.run_async())
    ready = asyncio.create_task(app.ready.wait())
    try:
        await asyncio.wait({running, ready}, timeout=12, return_when=asyncio.FIRST_COMPLETED)
        if running.done():
            await running
            raise AssertionError("输入会话在就绪前结束")
        assert ready.done(), "输入会话未就绪"
        yield app, pipe, running
    finally:
        ready.cancel()
        await asyncio.gather(ready, return_exceptions=True)
        if not running.done():
            if isinstance(app, StartupApp):
                app.action_quit()
            else:
                app.request_close()
        await asyncio.wait_for(running, 12)


@asynccontextmanager
async def selecting(items, *, hint=None, size=(100, 30)):
    with create_pipe_input() as pipe:
        app = StartupApp(items, model_hint=hint, input=pipe, output=RecordingOutput(*size))
        async with running_interface(app, pipe) as state:
            yield state


@asynccontextmanager
async def gateway():
    requests, connections = [], set()

    async def respond(reader, writer):
        task = asyncio.current_task()
        connections.add(task)
        try:
            raw = await reader.readuntil(b"\r\n\r\n")
            lines = raw.decode("ascii").split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
            payload = await reader.readexactly(int(headers["Content-Length"]))
            requests.append({"path": lines[0].split()[1], "headers": headers, "body": json.loads(payload)})
            packet = {"type": "response.completed", "response": {"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "入场后正文"}]}]}}
            body = ("data: " + json.dumps(packet) + "\n\n").encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            connections.discard(task)

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", requests
    finally:
        server.close()
        await server.wait_closed()
        for task in tuple(connections):
            task.cancel()
        await asyncio.gather(*connections, return_exceptions=True)


async def enter_application(monkeypatch, args, requests, *, selected=0, inspect=None, before_confirm=None):
    import dsh_lua.channels.tui.app as app_module
    import dsh_lua.channels.tui.selector as selector_module

    opened = []
    startup_type, chat_type = selector_module.StartupApp, app_module.TuiApp
    with create_pipe_input() as pipe, monkeypatch.context() as patches:
        output = RecordingOutput(160, 30)
        patches.setattr(selector_module, "StartupApp", lambda *values, **options: startup_type(*values, **options, input=pipe, output=output))
        patches.setattr(app_module, "TuiApp", lambda *values, **options: chat_type(*values, **options, input=pipe, output=output))

        async def interface(app, *, is_selection=False):
            async with running_interface(app, pipe) as (_, _, running):
                assert not requests
                if is_selection:
                    assert not opened
                    if before_confirm:
                        await before_confirm(app)
                    if selected:
                        for _ in range(selected):
                            await press(pipe, "\x1b[B")
                    await press(pipe, "\r")
                    return await asyncio.wait_for(running, 12)
                opened.append(app.controller)
                if inspect:
                    await inspect(app, pipe, requests)
                app.request_close()
                await asyncio.wait_for(running, 12)
                return app.exit_status

        patches.setattr(tui, "_interface", interface)
        result = await tui._run(args)
    return result, opened


@bounded
async def test_ac_ui_076(tmp_path):
    args = args_for(tmp_path, [candidate(), candidate("second", model="Other", label="备用连接")])
    async with selecting(load_choices(args, {})) as (app, pipe, running):
        await press(pipe, "oTh")
        assert [item.id for item in app.filtered_choices] == ["second"]
        assert "1 / 2" in app._get_status(100).plain
        await press(pipe, "\x15绝无匹配")
        await press(pipe, "\r")
        assert app.return_value is None and app.filtered_choices == [] and not running.done()
        await press(pipe, "\x1b")
        assert await running is None


@bounded
async def test_ac_ui_077(tmp_path, monkeypatch):
    monkeypatch.setenv("ENTRY_SECOND_KEY", "selected-account-token")
    async with gateway() as (url, requests):
        args = args_for(tmp_path, [candidate(base_url=url + "/first"), candidate("second", base_url=url + "/second", api_key_env="ENTRY_SECOND_KEY")])

        async def inspect(app, pipe, captured):
            assert app.controller.spec.model_transport.request_options["provider"] == "网关second"
            assert await app.controller.submit("选择第二连接")
            await reached(lambda: app.controller.state.turn_state == "succeeded")
            assert captured[0]["path"] == "/second/v1/responses"
            assert captured[0]["body"]["model"] == "same"
            assert captured[0]["headers"]["Authorization"] == "Bearer selected-account-token"

        _, opened = await enter_application(monkeypatch, args, requests, selected=1, inspect=inspect)
        assert len(opened) == len(requests) == 1


@bounded
async def test_ac_ui_078(tmp_path, monkeypatch):
    import dsh_lua.channels.tui.controller as controller_module
    from dsh_lua.host.tool_pool import ToolPool

    original, original_spawn = controller_module.open_application, ToolPool._spawn
    counts = {"applications": 0, "workers": 0}

    def tracked(spec):
        counts["applications"] += 1
        return original(spec)

    async def spawn(self):
        counts["workers"] += 1
        return await original_spawn(self)

    monkeypatch.setattr(controller_module, "open_application", tracked)
    monkeypatch.setattr(ToolPool, "_spawn", spawn)
    async with gateway() as (url, requests):
        args = args_for(tmp_path, [candidate(base_url=url)])

        async def before_confirm(app):
            assert counts == {"applications": 0, "workers": 0}
            assert not list(Path(tui._home()).glob("**/*.sqlite*")) and not requests
            app._on_key("c-c")
            assert counts == {"applications": 0, "workers": 0}

        async def inspect(app, pipe, captured):
            assert counts == {"applications": 1, "workers": 0} and not captured
            assert await app.controller.sessions() == []

        _, opened = await enter_application(monkeypatch, args, requests, inspect=inspect, before_confirm=before_confirm)
        assert len(opened) == 1 and requests == []


@pytest.mark.parametrize("mode", ["empty", "no-match"])
@bounded
async def test_ac_ui_080(tmp_path, mode):
    if mode == "empty":
        args = args_for(tmp_path, [])
        with pytest.raises(ApplicationError, match="empty_model_choices"):
            load_choices(args, {})
        return
    async with selecting(load_choices(args_for(tmp_path, [candidate()]), {})) as (app, pipe, running):
        await press(pipe, "xxx\r")
        assert not app.filtered_choices and app.return_value is None and not running.done()
        await press(pipe, "\x1b")
        assert await running is None


@pytest.mark.parametrize("invalid", [
    b'{"version":1,"version":1,"models":[]}', b'{"version":true,"models":[]}', b'{"version":1,"models":[],"extra":1}',
    b'\xff', b'{"version":1,"models":NaN}', b' ' * (1024 * 1024 + 1),
    {"unknown": 1}, {"api_key": "inline-secret"}, {"id": "中文"}, {"model": "m[0k]"}, {"model": "m[1.5k]"},
    {"effort": "wild"}, {"base_url": "http://public.invalid"}, {"base_url": "https://host.invalid/?key=secret"},
    {"api_key_env": "A=B"}, {"api_key_env": None}, {"label": "标题\n下一行"}, {"max_context": 128000}, {"model": 123},
    "duplicate-id", "directory", "symlink", "effort-conflict",
])
def test_ac_ui_081(tmp_path, invalid):
    args = args_for(tmp_path, [candidate()])
    path = args.models_file
    if isinstance(invalid, bytes):
        path.write_bytes(invalid)
    elif isinstance(invalid, dict):
        config(tmp_path, [candidate(**invalid)])
    elif invalid == "duplicate-id":
        config(tmp_path, [candidate(), candidate()])
    elif invalid == "directory":
        args.models_file = tmp_path
    elif invalid == "symlink":
        link = tmp_path / "link.json"
        link.symlink_to(path)
        args.models_file = link
    else:
        args.effort = "high"
    with pytest.raises(ApplicationError):
        load_choices(args, {})


@pytest.mark.parametrize("models,hint", [([candidate()], None), ([candidate()], "same"),
    ([candidate(), candidate("second")], "same"), ([candidate(), candidate("second")], "missing")])
@bounded
async def test_ac_ui_082(tmp_path, models, hint):
    async with selecting(load_choices(args_for(tmp_path, models), {}), hint=hint) as (app, pipe, running):
        assert app.return_value is None and len(app.filtered_choices) == len(models) and not running.done()
        if hint == "missing":
            assert "未匹配" in app.notice
        await press(pipe, "\r")
        result = await running
    assert isinstance(result, ModelChoice)
    with pytest.raises(FrozenInstanceError):
        result.id = "other"


@bounded
async def test_ac_ui_083(tmp_path, monkeypatch):
    import dsh_lua.channels.tui.app as app_module

    home = tmp_path / "history-home"
    requests = []

    async def model(request):
        requests.append(request)
        yield "历史正文"

    async with open_application(ApplicationSpec(project_home=home, model_transport=model)) as backend:
        handle = await backend.start_turn(RunInput("历史问题"))
        await handle.result()
        project = (await backend.invoke("project_info", {}))["project_id"]
    requests.clear()
    monkeypatch.setenv("DSH_LUA_HOME", str(home))
    for key in ("MODEL", "DSH_API_KEY", "DSH_BASE_URL", "EFFORT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(tui, "load_choices", lambda *args: pytest.fail("只读历史不选择模型"))
    args = tui._parser().parse_args(["--project", project, "--session", handle.session_id])
    chat_type = app_module.TuiApp
    with create_pipe_input() as pipe:
        monkeypatch.setattr(app_module, "TuiApp", lambda *values, **options: chat_type(*values, **options, input=pipe, output=RecordingOutput(140, 30)))

        async def interface(app, **options):
            assert not isinstance(app, StartupApp)
            async with running_interface(app, pipe):
                assert app.controller.state.is_history
                assert "历史正文" in app.controller.state.transcript()
                assert "未选择执行模型" in build_statusline(app.controller.state, {}, 140).plain
            return 0

        monkeypatch.setattr(tui, "_interface", interface)
        assert await tui._run(args) == 0
    assert requests == []


@bounded
async def test_ac_ui_084(tmp_path, monkeypatch):
    async with gateway() as (url, requests):
        args = args_for(tmp_path, [candidate(model="window-model[1m]", effort="high", base_url=url)])

        async def inspect(app, pipe, captured):
            spec = app.controller.spec
            options = spec.model_transport.request_options
            assert spec.max_context == options["max_context"] == 1000000
            assert "1m(声明)" in build_statusline(app.controller.state, options, 140).plain
            assert await app.controller.submit("窗口绑定")
            await reached(lambda: app.controller.state.turn_state == "succeeded")
            payload = captured[0]["body"]
            assert payload["model"] == "window-model" and payload["reasoning"]["effort"] == "high"

        await enter_application(monkeypatch, args, requests, inspect=inspect)
        assert len(requests) == 1


@bounded
async def test_ac_ui_096(tmp_path, monkeypatch):
    monkeypatch.delenv("MISSING_CREDENTIAL", raising=False)
    monkeypatch.setenv("DSH_API_KEY", "不得回退")
    items = load_choices(args_for(tmp_path, [candidate(api_key_env="MISSING_CREDENTIAL"), candidate("second")]), {})
    async with selecting(items) as (app, pipe, running):
        await press(pipe, "\r")
        assert app.return_value is None and app.selected == 0 and not running.done()
        assert "凭据引用不存在" in app.notice
        await press(pipe, "\x1b")
        assert await running is None


@pytest.mark.parametrize("sequence", ["\x1b", "\x11"])
@bounded
async def test_model_entry_cancel_has_no_backend_or_storage(tmp_path, monkeypatch, sequence):
    import dsh_lua.channels.tui.controller as controller_module
    import dsh_lua.channels.tui.selector as selector_module
    from dsh_lua.host.tool_pool import ToolPool

    original, original_spawn = controller_module.open_application, ToolPool._spawn
    counts = {"applications": 0, "workers": 0}

    def tracked(spec):
        counts["applications"] += 1
        return original(spec)

    async def spawn(self):
        counts["workers"] += 1
        return await original_spawn(self)

    monkeypatch.setattr(controller_module, "open_application", tracked)
    monkeypatch.setattr(ToolPool, "_spawn", spawn)
    startup_type = selector_module.StartupApp
    async with gateway() as (url, requests):
        args = args_for(tmp_path, [candidate(base_url=url)])
        with create_pipe_input() as pipe:
            monkeypatch.setattr(selector_module, "StartupApp", lambda *values, **options: startup_type(*values, **options, input=pipe, output=RecordingOutput()))

            async def interface(app, *, is_selection=False):
                assert is_selection
                async with running_interface(app, pipe) as (_, _, running):
                    assert counts == {"applications": 0, "workers": 0}
                    await press(pipe, sequence)
                    return await running

            monkeypatch.setattr(tui, "_interface", interface)
            assert await tui._run(args) == 0
        assert requests == []
    assert counts == {"applications": 0, "workers": 0}
    assert not list(Path(tui._home()).glob("**/*.sqlite*"))


@bounded
async def test_model_entry_control_c_does_not_cancel_selection(tmp_path):
    items = load_choices(args_for(tmp_path, [candidate(), candidate("second")]), {})
    async with selecting(items) as (app, pipe, running):
        await press(pipe, "sec")
        await press(pipe, "\x03")
        assert app.band.buffer.text == "sec" and app.selected == 0
        assert app.filtered_choices == [items[1]] and not running.done()
        assert "没有运行" in app.notice
        await press(pipe, "\r")
        assert await running is items[1]


@bounded
async def test_model_entry_bracketed_paste_is_only_a_filter(tmp_path):
    items = load_choices(args_for(tmp_path, [candidate(), candidate("second")]), {})
    async with selecting(items) as (app, pipe, running):
        await press(pipe, "\x1b[200~second\x1b[201~")
        assert app.band.buffer.text == "second" and app.filtered_choices == [items[1]]
        assert app.return_value is None and not running.done()
        await press(pipe, "\r")
        assert await running is items[1]


@bounded
async def test_model_entry_nonfullscreen_band_erases_without_printing_candidates(tmp_path, monkeypatch):
    items = load_choices(args_for(tmp_path, [candidate(), candidate("second")]), {})
    output = RecordingOutput()
    with create_pipe_input() as pipe:
        app = StartupApp(items, input=pipe, output=output)
        original_print, commits = app.band.print_above, []

        async def tracked_print(text):
            commits.append(text)
            return await original_print(text)

        monkeypatch.setattr(app.band, "print_above", tracked_print)
        application = app.band.application
        assert not application.full_screen and not application.mouse_support()
        assert application.erase_when_done
        async with running_interface(app, pipe) as (_, _, running):
            assert application.full_screen is False
            for needle in ("first", "second", "absent", ""):
                app.band.buffer.text = needle
                app.band.invalidate()
                await asyncio.sleep(0.03)
            assert not running.done() and app.return_value is None
            await press(pipe, "\x1b")
            assert await running is None
    assert commits == []
    assert not any("\x1b[?1049h" in write or "\x1b[?1000h" in write or "\x1b[?1006h" in write for write in output.writes)
