"""公开内容的安全文本与有界工具结果投影。"""

import json
import re
import unicodedata


# 有结束符时连 UTF-8 标题一起丢掉。没有结束符时只吃可打印 ASCII，避免吞掉后面的正文。
_OSC = r"(?:\x1b\]|\x9d)(?:[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)|[\x20-\x7e]*)"
_CONTROL = re.compile(_OSC + r"|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]")
_TOOL_ESCAPE = re.compile(_OSC + r"|\x1b\[([0-9;]*)m|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]")
_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_NAMED = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
          "bright_black", "bright_red", "bright_green", "bright_yellow",
          "bright_blue", "bright_magenta", "bright_cyan", "bright_white")
_SECRET_KEY = re.compile(r"api.?key|authorization|password|secret|token|credential|_private|reasoning", re.I)
_SECRET_VALUE = re.compile(r"(?i)(bearer\s+\S+|(?:api[_-]?key|token|password|secret|authorization)\s*[=:]\s*[^\s&,;]+)")
_URL_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s#]*", re.I)
_URL_AUTH = re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@", re.I)


def safe_text(value):
    text = _CONTROL.sub("", str(value)).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(char for char in text if char in "\n\t" or ord(char) in {0x200C, 0x200D}
                   or unicodedata.category(char) not in {"Cc", "Cf", "Cs"})


def _keep_sgr(match):
    return match.group(0) if match.lastindex and match.group(1) is not None else ""


def tool_channel_text(value):
    """工具通道保留 SGR，清屏、OSC 和其它控制序列丢掉。"""
    text = _TOOL_ESCAPE.sub(_keep_sgr, str(value)).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(char for char in text if char in "\n\t\x1b" or ord(char) in {0x200C, 0x200D}
                   or unicodedata.category(char) not in {"Cc", "Cf", "Cs"})
    text = _URL_AUTH.sub(r"\1[已隐藏]@", text)
    text = _URL_QUERY.sub(r"\1?[已隐藏]", text)
    return _SECRET_VALUE.sub("[已隐藏]", text)


def sgr_plain(value):
    return _SGR.sub("", value)


class SgrStyle:
    """跨行保留的 SGR 状态，只覆盖调用方还没指定的颜色。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.bold = self.dim = self.italic = self.underline = self.strike = self.reverse = False
        self.fg = self.bg = None

    def feed(self, text):
        pieces = []
        cursor = 0
        for match in _SGR.finditer(text):
            if match.start() > cursor:
                pieces.append((text[cursor:match.start()], self.overlay()))
            self._apply(match.group(1))
            cursor = match.end()
        if cursor < len(text):
            pieces.append((text[cursor:], self.overlay()))
        return pieces

    def overlay(self):
        parts = []
        if self.reverse:
            parts.append("reverse")
        if self.bold:
            parts.append("bold")
        if self.dim:
            parts.append("dim")
        if self.italic:
            parts.append("italic")
        if self.underline:
            parts.append("underline")
        if self.strike:
            parts.append("strike")
        if self.fg:
            parts.append(self.fg)
        if self.bg:
            parts.append("on " + self.bg)
        return " ".join(parts)

    def _apply(self, params):
        codes = [int(item) if item.isdigit() else 0 for item in params.split(";")] or [0]
        if not codes:
            codes = [0]
        index = 0
        while index < len(codes):
            code = codes[index]
            if code == 0:
                self.reset()
            elif code == 1:
                self.bold = True
            elif code == 2:
                self.dim = True
            elif code == 3:
                self.italic = True
            elif code == 4:
                self.underline = True
            elif code == 7:
                self.reverse = True
            elif code == 9:
                self.strike = True
            elif code == 22:
                self.bold = self.dim = False
            elif code == 23:
                self.italic = False
            elif code == 24:
                self.underline = False
            elif code == 27:
                self.reverse = False
            elif code == 29:
                self.strike = False
            elif code in {38, 48}:
                index = self._extended(codes, index, code)
            elif 30 <= code <= 37:
                self.fg = _NAMED[code - 30]
            elif code == 39:
                self.fg = None
            elif 40 <= code <= 47:
                self.bg = _NAMED[code - 40]
            elif code == 49:
                self.bg = None
            elif 90 <= code <= 97:
                self.fg = _NAMED[code - 90 + 8]
            elif 100 <= code <= 107:
                self.bg = _NAMED[code - 100 + 8]
            index += 1

    def _extended(self, codes, index, code):
        field = "fg" if code == 38 else "bg"
        if index + 1 >= len(codes):
            return index
        kind = codes[index + 1]
        if kind == 5 and index + 2 < len(codes):
            setattr(self, field, _indexed(codes[index + 2]))
            return index + 2
        if kind == 2 and index + 4 < len(codes):
            red, green, blue = (item & 255 for item in codes[index + 2:index + 5])
            setattr(self, field, f"#{red:02x}{green:02x}{blue:02x}")
            return index + 4
        return index + 1


def _indexed(value):
    value %= 256
    if value < 16:
        return _NAMED[value]
    if value >= 232:
        level = 8 + (value - 232) * 10
        return f"#{level:02x}{level:02x}{level:02x}"
    value -= 16
    red, green, blue = value // 36, (value // 6) % 6, value % 6

    def level(channel):
        return 0 if channel == 0 else 55 + channel * 40

    return f"#{level(red):02x}{level(green):02x}{level(blue):02x}"


def combine_style(base, overlay):
    if not overlay:
        return base
    words = set(overlay.split())
    colors = words - {"bold", "dim", "italic", "underline", "strike", "reverse"}
    if not colors and "on" not in words:
        return f"{overlay} {base}"
    if overlay.startswith("on ") or " on " in f" {overlay} ":
        return overlay
    background = " on " + base.split(" on ", 1)[1] if " on " in base else ""
    return overlay + background


def public_text(value):
    text = _URL_AUTH.sub(r"\1[已隐藏]@", safe_text(value))
    text = _URL_QUERY.sub(r"\1?[已隐藏]", text)
    return _SECRET_VALUE.sub("[已隐藏]", text)


def public_value(value):
    if isinstance(value, dict):
        return {public_text(key): "[已隐藏]" if _SECRET_KEY.search(str(key)) else public_value(item)
                for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [public_value(item) for item in value]
    return public_text(value) if isinstance(value, str) else value


def tool_identity(event):
    display = event.get("display")
    target = public_text(display) if isinstance(display, str) else ""
    return public_text(event.get("name", "工具")) + (" · " + target if target else "")


def tool_label(event):
    name = public_text(event.get("name") or "工具")
    display = event.get("display")
    target = public_text(display) if isinstance(display, str) else ""
    return f"{name}({target})" if target else name


_STDERR_MARK = "\u200d"


def _marked(text, mark):
    return "\n".join(mark + line for line in text.split("\n"))


def tool_result_text(result):
    rows = []
    if result.get("code"):
        rows.append("Error: " + public_text(result["code"]))
    value = result.get("value")
    if isinstance(value, dict):
        rows.extend(_result_fields(value))
    elif value is not None:
        rows.append(public_text(value) if isinstance(value, str) else json.dumps(public_value(value), ensure_ascii=False))
    if sum(map(len, rows)) + max(0, len(rows) - 1) <= 4096:
        return "\n".join(rows)
    # 各输出通道共享预算，避免长stdout吞掉stderr及退出信息。
    lower, upper = 0, 4096
    while lower < upper:
        limit = (lower + upper + 1) // 2
        if sum(min(len(row), limit) for row in rows) + len(rows) - 1 <= 4096:
            lower = limit
        else:
            upper = limit - 1
    return "\n".join(row[:lower] for row in rows) + "\n[output truncated to 4096 characters]"


def _result_fields(value):
    rows = []
    if "exit_code" in value:
        rows.append(f"Exit code {value['exit_code']}")
    if value.get("is_truncated"):
        rows.append("[output truncated]")
    for key, mark in (("text", ""), ("stdout", ""), ("stderr", _STDERR_MARK)):
        if isinstance(value.get(key), str) and value[key]:
            rows.append(_marked(tool_channel_text(value[key]), mark))
    remaining = {key: item for key, item in value.items() if key not in {"text", "stdout", "stderr", "exit_code", "is_truncated"}}
    if remaining:
        rows.append(json.dumps(public_value(remaining), ensure_ascii=False, separators=(", ", ": ")))
    return rows
