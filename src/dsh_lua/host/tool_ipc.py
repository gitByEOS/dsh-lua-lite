"""工具进程只交换限长、完整的结构化消息。"""

import json

from dsh_lua.host.workspace_files import LIMIT


FRAME_LIMIT = LIMIT * 5


def packet(value):
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
    if len(encoded) > FRAME_LIMIT:
        raise ValueError("工具消息超限")
    return encoded


def invalid_constant(value):
    raise ValueError("工具消息包含非有限数值")


def unpack(line):
    if not line.endswith(b"\n") or len(line) > FRAME_LIMIT:
        raise ValueError("工具消息缺失或超限")
    value = json.loads(line, parse_constant=invalid_constant)
    if type(value) is not dict:
        raise ValueError("工具消息必须是记录")
    return value
