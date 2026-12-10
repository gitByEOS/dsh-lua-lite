"""入场配置、原生编辑缓冲与纯选择动作，不替代真实终端验收。"""

import argparse
import asyncio
from dataclasses import FrozenInstanceError
import json
import signal
from types import SimpleNamespace

from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
import pytest

from dsh_lua import ApplicationError
from dsh_lua.channels import tui
from dsh_lua.channels.tui.selector import StartupApp
from dsh_lua.channels.tui.startup import ModelChoice, load_choices, resolve_api_key


class TerminalOutput(DummyOutput):
    def __init__(self, width=100, height=30):
        self.size = Size(rows=height, columns=width)

    def get_size(self):
        return self.size


def arguments(**values):
    return argparse.Namespace(**{"models_file": None, "model": None, "effort": None, **values})


def candidate(**values):
    return {"id": "primary", "label": "主连接", "provider": "网关甲", "base_url": "https://example.invalid", "model": "模型[128k]", **values}


def choices_file(tmp_path, models):
    path = tmp_path / "models.json"
    path.write_text(json.dumps({"version": 1, "models": models}, ensure_ascii=False), encoding="utf-8")
    return path


def choices():
    return [ModelChoice("one", "第一连接", "甲", "https://a.invalid", "same", None, None, None),
            ModelChoice("two", "第二连接", "乙", "https://b.invalid", "Other", "high", 128000, None)]


def test_default_choice_is_immutable_and_keeps_only_credential_reference():
    items = load_choices(arguments(), {"MODEL": "模型[128k]", "DSH_BASE_URL": "https://example.invalid", "DSH_API_KEY": "secret"})
    assert len(items) == 1
    assert items[0].model == "模型" and items[0].max_context == 128000
    assert items[0].api_key_env == "DSH_API_KEY" and "secret" not in repr(items)
    with pytest.raises(FrozenInstanceError):
        items[0].model = "另一个模型"


def test_file_choices_do_not_inherit_global_connection(tmp_path):
    args = arguments(models_file=choices_file(tmp_path, [candidate(), candidate(id="other", provider="网关乙")]), model="不存在")
    items = load_choices(args, {"DSH_BASE_URL": "https://wrong.invalid", "DSH_API_KEY": "secret", "EFFORT": "wrong"})
    assert [item.id for item in items] == ["primary", "other"]
    assert all(item.base_url == "https://example.invalid" and item.api_key_env is None for item in items)


@pytest.mark.parametrize("change", [{"unknown": 1}, {"api_key": "secret"}, {"id": "错误"}, {"model": "模型[0k]"}, {"effort": "wild"}, {"base_url": "https://example.invalid/?token=secret"}, {"api_key_env": "A=B"}, {"label": "标题\n下一行"}])
def test_invalid_candidate_is_rejected_before_business(tmp_path, change):
    args = arguments(models_file=choices_file(tmp_path, [candidate(**change)]))
    with pytest.raises(ApplicationError):
        load_choices(args, {})


def test_credential_resolution_never_falls_back():
    choice = ModelChoice("one", "连接", "网关", "https://example.invalid", "模型", None, None, "MISSING")
    with pytest.raises(ApplicationError, match="missing_model_credential"):
        resolve_api_key(choice, {"DSH_API_KEY": "wrong"})


def test_selector_actions_filter_native_buffer_and_bind_stable_identity():
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput())
        assert isinstance(app.band.buffer, Buffer)
        assert app.return_value is None and not app.ready.is_set()
        app.action_move(1)
        assert app.selected == 1
        app.band.buffer.text = "第ER"
        assert [item.id for item in app.filtered_choices] == ["two"]
        assert app.selected == 0
        app.action_confirm()
        assert app.return_value is app.choices[1]


@pytest.mark.parametrize("hint,index", [("Other", 1), ("two", 1), ("missing", 0), (None, 0)])
def test_model_hint_preserves_all_choices_until_confirmation(hint, index):
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), model_hint=hint, input=pipe, output=TerminalOutput())
        assert app.selected == index and app.return_value is None
        assert app.filtered_choices == list(app.choices)
        assert ("未匹配" in app.notice) == (hint == "missing")


@pytest.mark.parametrize("size,is_confirmed", [((39, 30), False), ((100, 9), False), ((39, 9), False), ((40, 10), True)])
def test_confirmation_uses_actual_terminal_minimum(size, is_confirmed):
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput(*size))
        app.action_confirm()
        assert (app.return_value is not None) is is_confirmed
        assert ("尺寸不足" in app.notice) is not is_confirmed


@pytest.mark.parametrize("items", [[], choices()])
def test_empty_and_unmatched_choices_cannot_confirm(items):
    with create_pipe_input() as pipe:
        app = StartupApp(items, input=pipe, output=TerminalOutput())
        app.band.buffer.text = "绝无匹配"
        app.action_move(1)
        app.action_confirm()
        assert app.selected == 0 and app.return_value is None
        assert app.filtered_choices == [] and "无匹配" in app.notice
        app.action_quit()
        assert app.return_value is None


@pytest.mark.parametrize("credential", [None, "含中文", "with space", "with\nnewline"])
def test_credential_failure_keeps_selection_and_never_discloses_value(monkeypatch, credential):
    name = "SELECTOR_CREDENTIAL"
    monkeypatch.delenv(name, raising=False)
    if credential is not None:
        monkeypatch.setenv(name, credential)
    item = ModelChoice("private", "私有连接", "甲", "https://a.invalid", "same", None, None, name)
    with create_pipe_input() as pipe:
        app = StartupApp([item, *choices()], input=pipe, output=TerminalOutput())
        app.action_confirm()
        assert app.return_value is None and app.selected == 0
        text = app._get_panel(300, 12).plain + app._get_status(300).plain
        assert name in text
        if credential is not None:
            assert credential not in text


def test_control_c_preserves_filter_and_selection_without_quitting():
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput())
        app.band.buffer.text = "连"
        app.action_move(1)
        assert app._on_key("c-c")
        assert app.return_value is None and app.selected == 1
        assert app.band.buffer.text == "连" and "没有运行" in app.notice
        assert not app._on_key("space")


def test_band_rows_fill_the_height_and_idle_polling_stays_off():
    from rich.text import Text

    from dsh_lua.channels.tui.terminal import TerminalBand

    with create_pipe_input() as pipe:
        band = TerminalBand(lambda width, height: Text(""), lambda width: Text("model"), lambda: "",
                            lambda name: True, lambda: None, input=pipe, output=TerminalOutput(width=80, height=24))
        split = band.application.layout.container.floats[0].content
        assert sum(child.height().preferred for child in split.children) == band.height == 16
        assert band.application.terminal_size_polling_interval is None


def test_input_band_is_one_row_until_the_draft_wraps_or_breaks():
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput(width=20, height=16))
        assert app.band.input_height == 1
        app.band.buffer.text = "sdf"
        assert app.band.input_height == 1
        app.band.buffer.text = "第一行\n第二行"
        assert app.band.input_height == 2
        app.band.buffer.text = "一\n二\n三\n四"
        assert app.band.input_height == 3
        app.band.buffer.text = "字" * 40
        assert app.band.input_height == 3


def test_gray_terminal_emits_256_color_for_the_selection(monkeypatch):
    from rich.text import Text

    from dsh_lua.channels.tui.terminal import formatted, terminal_colors

    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("PROMPT_TOOLKIT_COLOR_DEPTH", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    depth, system = terminal_colors()
    assert depth == "DEPTH_8_BIT" and system == "256"
    ansi = formatted(Text("选中", style="#bce4ff"), 20).value
    assert "38;5;153" in ansi and "38;2;" not in ansi


def test_selected_model_row_is_cyan_text_on_one_line():
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput(width=16, height=8))
        panel = app._get_panel(16, 8)
        styles = [str(span.style) for span in panel.spans]
        assert "#bce4ff" in styles
        assert all(" on " not in style for style in styles)
        assert all(line.cell_len <= 16 for line in panel.split("\n"))


def test_refresh_is_not_a_model_and_only_then_requests_again():
    calls = []

    def refresh():
        calls.append("go")
        return [ModelChoice("new", "新", "甲", "https://a.invalid", "next", None, 1000000, None)]

    with create_pipe_input() as pipe:
        app = StartupApp(choices(), on_refresh=refresh, input=pipe, output=TerminalOutput())
        lines = [line.strip() for line in app._get_panel(80, 12).plain.splitlines() if line.strip()]
        assert lines[-1] == "refresh" and lines[1].startswith("›") and "refresh" not in lines[1]
        app.action_move(-1)
        app.action_confirm()
        assert calls == ["go"] and app.return_value is None
        assert [item.model for item in app.choices] == ["next"] and "已刷新 1 个模型" in app.notice
        app.action_confirm()
        assert app.return_value is app.choices[0]


def test_choice_line_shows_only_the_model_name():
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput())
        text = app._get_panel(300, 12).plain
        assert "› same" in text and "  Other[128k]" in text
        assert "档位未指定" not in text and "Responses" not in text and "第一连接" not in text


def test_long_list_keeps_selected_identity_visible_in_bounded_panel():
    items = [ModelChoice(f"choice-{index}", "连接", "甲", "https://a.invalid", f"model-{index}", None, None, None) for index in range(30)]
    with create_pipe_input() as pipe:
        app = StartupApp(items, input=pipe, output=TerminalOutput())
        app.action_move(29)
        panel = app._get_panel(60, 6)
        assert "model-29" in panel.plain and "model-0" not in panel.plain
        assert len(panel.plain.splitlines()) <= 6
        assert all(line.cell_len <= 60 for line in panel.split("\n"))


@pytest.mark.parametrize("size", [(1, 0), (1, 1), (5, 2), (20, 3)])
def test_narrow_panel_respects_available_cells(size):
    width, height = size
    with create_pipe_input() as pipe:
        app = StartupApp(choices(), input=pipe, output=TerminalOutput())
        for needle in ("", "绝无匹配"):
            app.band.buffer.text = needle
            panel = app._get_panel(width, height)
            assert len(panel.plain.splitlines()) <= height
            assert all(line.cell_len <= width for line in panel.split("\n"))


def test_quit_before_terminal_start_does_not_restart_selection():
    async def run():
        with create_pipe_input() as pipe:
            app = StartupApp(choices(), input=pipe, output=TerminalOutput())
            app.action_quit()
            assert await app.run_async() is None
            assert not app.ready.is_set() and not app.band.application.is_running

    asyncio.run(run())


def test_selection_signal_handler_precedes_terminal_and_is_removed(monkeypatch):
    async def run():
        handlers = {}
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "add_signal_handler", lambda number, callback: handlers.__setitem__(number, callback))
        monkeypatch.setattr(loop, "remove_signal_handler", lambda number: handlers.pop(number))
        calls = []

        async def start():
            assert set(handlers) == {signal.SIGINT, signal.SIGTERM}
            handlers[signal.SIGTERM]()
            return None

        app = SimpleNamespace(run_async=start, action_quit=lambda: calls.append("quit"))
        assert await tui._interface(app, is_selection=True) is None
        assert calls == ["quit"] and handlers == {}

    asyncio.run(run())
