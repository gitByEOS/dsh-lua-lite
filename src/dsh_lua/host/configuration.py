"""读取显式装配文件。两个入口共用这一处，不各自解析 JSON。"""

import json
import math
import os
from pathlib import Path
import stat

from dsh_lua.api import ApplicationError


_MAX_BYTES = 1024 * 1024
_TEAM_OFF = {"defaultEnabled": False, "forceDisabled": True}


def _record(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("配置键不能重复")
        result[key] = value
    return result


def _check_value(value, depth=0):
    if depth > 64:
        raise ValueError("配置嵌套过深")
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("配置数值必须有限")
    elif isinstance(value, int) and not -(2**63) <= value < 2**63:
        raise ValueError("配置整数超出范围")
    elif isinstance(value, list):
        for item in value:
            _check_value(item, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_value(key, depth + 1)
            _check_value(item, depth + 1)


def read_configuration(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("配置必须是普通文件")
            payload = source.read(_MAX_BYTES + 1)
        if len(payload) > _MAX_BYTES:
            raise ValueError("配置超过字节上限")
        value = json.loads(payload.decode("utf-8"), object_pairs_hook=_record)
        _check_value(value)
        if not isinstance(value, dict) or value.keys() - {"user_overlay", "caller_overlay"}:
            raise ValueError("配置只接受显式装配覆盖")
        for overlay in value.values():
            if not isinstance(overlay, list) or any(not isinstance(item, dict) for item in overlay):
                raise ValueError("覆盖必须是对象列表")
        return value
    except (OSError, ValueError, RecursionError):
        raise ApplicationError("invalid_cli_config") from None


def disable_team_overlay(assembly):
    """把关闭团队写进调用方覆盖。已有 agent-team 替换时改它的配置。"""
    result = dict(assembly or {})
    overlay = [dict(item) for item in result.get("caller_overlay") or ()]
    for item in overlay:
        if item.get("op") == "replace" and item.get("id") == "agent-team":
            config = dict(item.get("config") or {})
            config.update(_TEAM_OFF)
            item["config"] = config
            item.setdefault("plugin", "agent-team")
            result["caller_overlay"] = overlay
            return result
    overlay.append({
        "op": "replace", "id": "agent-team", "plugin": "agent-team",
        "config": dict(_TEAM_OFF),
    })
    result["caller_overlay"] = overlay
    return result
