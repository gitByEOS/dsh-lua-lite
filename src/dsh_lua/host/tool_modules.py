"""可信工具源码在应用打开时固定，不接受工作区或模型路径。"""

from collections.abc import Mapping
from importlib.resources import files
import re
from types import MappingProxyType

from dsh_lua.api import ApplicationError
from dsh_lua.host.tool_ipc import packet


MODULE_NAME = re.compile(r"tools(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
EXPORT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def packaged_modules(directory, prefix="tools"):
    for item in directory.iterdir():
        if item.is_dir():
            yield from packaged_modules(item, prefix + "." + item.name)
        elif item.name.endswith(".lua"):
            yield prefix + "." + item.name.removesuffix(".lua"), item.read_text(encoding="utf-8")


def module_snapshot(overrides):
    if not isinstance(overrides, Mapping):
        raise ApplicationError("invalid_tool_modules")
    try:
        sources = dict(packaged_modules(files("dsh_lua._lua").joinpath("tools")))
        sources.update(overrides)
        for name, source in sources.items():
            if type(name) is not str or MODULE_NAME.fullmatch(name) is None:
                raise ValueError("工具模块名必须是逻辑标识符")
            if type(source) is not str or not source.strip():
                raise ValueError("工具源码不能为空")
            source.encode("utf-8")
        packet({"kind": "initialize", "modules": sources})
    except (ValueError, TypeError, UnicodeError) as error:
        raise ApplicationError("invalid_tool_modules") from error
    return MappingProxyType(sources)
