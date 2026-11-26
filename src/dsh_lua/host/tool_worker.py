"""独立 Lua 进程只加载已安装模块，经父进程请求文件能力。"""

from importlib.resources import files
import json
import sys

from lupa.lua54 import LuaRuntime, lua_type

from dsh_lua.host.tool_process import LIMIT, TARGETS, packet


def receive():
    line = sys.stdin.buffer.readline(LIMIT * 5)
    if not line.endswith(b"\n"):
        raise ValueError("工具消息缺失或超限")
    return json.loads(line)


def send(value):
    sys.stdout.buffer.write(packet(value))
    sys.stdout.buffer.flush()


def to_value(value, depth=0):
    if lua_type(value) != "table":
        return value
    if depth >= 16:
        raise ValueError("工具结果嵌套过深")
    keys = list(value)
    if keys and all(type(key) is int for key in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
        return [to_value(value[index], depth + 1) for index in range(1, len(keys) + 1)]
    if not all(type(key) is str for key in keys):
        raise ValueError("工具结果必须是记录或连续数组")
    return {key: to_value(item, depth + 1) for key, item in value.items()}


def main():
    request = receive()
    target = request["executor"]
    operation = TARGETS[(target["module"], target["export"])]
    if request["name"] != operation:
        raise ValueError("工具名称与执行入口不匹配")
    lua = LuaRuntime(register_eval=False, register_builtins=False)

    def dispatch(name, arguments):
        send({"operation": name, "arguments": to_value(arguments)})
        return lua.table_from(receive(), recursive=True)

    module = files("dsh_lua._lua").joinpath("tools", "workspace.lua").read_text(encoding="utf-8")
    initialize = lua.eval('function(source, dispatch) local env = {utf8 = utf8, type = type};'
                         'local load_module = assert(load(source, "@tools.workspace", "t", env)); '
                         'return load_module(), {await = function(name, args) return dispatch(name, args) end} end',
                         )
    handlers, api = initialize(module, dispatch)
    result = handlers[target["export"]](lua.table_from(request["arguments"], recursive=True), api)
    send({"kind": "result", "result": to_value(result)})
