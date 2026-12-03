"""公开内容的安全文本与有界工具结果投影。"""

import json
import re
import unicodedata


_CONTROL = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_]")
_SECRET_KEY = re.compile(r"api.?key|authorization|password|secret|token|credential|_private|reasoning", re.I)
_SECRET_VALUE = re.compile(r"(?i)(bearer\s+\S+|(?:api[_-]?key|token|password|secret|authorization)\s*[=:]\s*[^\s&,;]+)")
_URL_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s#]*", re.I)
_URL_AUTH = re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@", re.I)


def safe_text(value):
    text = _CONTROL.sub("", str(value)).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(char for char in text if char in "\n\t" or ord(char) in {0x200C, 0x200D}
                   or unicodedata.category(char) not in {"Cc", "Cf", "Cs"})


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


def tool_result_text(result):
    rows = []
    if result.get("code"):
        rows.append("错误：" + public_text(result["code"]))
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
    return "\n".join(row[:lower] for row in rows) + "\n[结果过长，最多显示4096字符]"


def _result_fields(value):
    rows = []
    if "exit_code" in value:
        rows.append(f"退出码：{value['exit_code']}")
    if value.get("is_truncated"):
        rows.append("[工具输出已截断]")
    for key, label in (("text", ""), ("stdout", "标准输出：\n"), ("stderr", "标准错误：\n")):
        if isinstance(value.get(key), str) and value[key]:
            rows.append(label + public_text(value[key]))
    remaining = {key: item for key, item in value.items() if key not in {"text", "stdout", "stderr", "exit_code", "is_truncated"}}
    if remaining:
        rows.append(json.dumps(public_value(remaining), ensure_ascii=False, separators=(", ", ": ")))
    return rows
