"""样式格自比、颜色维和横线对齐。"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

_SPEC = spec_from_file_location("tui_style", Path(__file__).parents[1] / "tui_style.py")
style = module_from_spec(_SPEC)
_SPEC.loader.exec_module(style)
diff = style.diff


def _cell(char, fg="default"):
    return (char, fg, "default", False, False, False, False)


def _row(text, fg="default"):
    return tuple(_cell(char, fg) for char in text)


def test_ac_ui_146():
    blank = _row("    ")
    rule = _row("────────", "585858")
    prompt = (_cell(">", "dddddd"), _cell(" "), _cell(" "), _cell(" "),
              _cell(" "), _cell(" "), _cell(" "), _cell(" "))
    idle = (blank, rule, prompt)
    assert diff(idle, idle) == []
    recolored = (blank, rule, (_cell(">", "ff0000"),) + prompt[1:])
    runs = diff(idle, recolored)
    assert len(runs) == 1 and runs[0]["changes"]["fg"] == ("dddddd", "ff0000")
    reply = (_cell("⏺", "dddddd"), _cell("甲"), _cell(" "), _cell(" "),
             _cell(" "), _cell(" "), _cell(" "), _cell(" "))
    moved = diff(idle, (reply, blank, rule, prompt))
    assert any("⏺" in run["text"] and run["changes"]["fg"][1] == "dddddd" for run in moved)
    assert all("─" not in run["text"] for run in moved)
