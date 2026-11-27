"""常驻进程每次重建 Lua state，仅经父进程请求宿主能力。"""

import math
import sys

from lupa.lua54 import LuaRuntime, lua_type

from dsh_lua.host.tool_ipc import FRAME_LIMIT, packet, unpack


def receive():
    line = sys.stdin.buffer.readline(FRAME_LIMIT + 1)
    if not line:
        return None
    return unpack(line)


def send(value):
    sys.stdout.buffer.write(packet(value))
    sys.stdout.buffer.flush()


def to_value(value, ancestors=None):
    if lua_type(value) != "table":
        if value is None or type(value) in (str, bool, int):
            return value
        if type(value) is float and math.isfinite(value):
            return value
        raise ValueError("工具结果必须是结构化值")
    ancestors = ancestors or set()
    if len(ancestors) >= 64:
        raise ValueError("工具结果嵌套过深")
    identity = repr(value)
    if identity in ancestors:
        raise ValueError("工具结果包含循环")
    ancestors.add(identity)
    try:
        keys = list(value)
        if keys and all(type(key) is int for key in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
            return [to_value(value[index], ancestors) for index in range(1, len(keys) + 1)]
        if not all(type(key) is str for key in keys):
            raise ValueError("工具结果必须是记录或连续数组")
        return {key: to_value(item, ancestors) for key, item in value.items()}
    finally:
        ancestors.remove(identity)


INITIALIZE = """
function(sources, dispatch)
    local loaded = {}
    local require_module
    local function environment()
        return {
            _VERSION = _VERSION, assert = assert, error = error, ipairs = ipairs, next = next, pairs = pairs,
            pcall = pcall, xpcall = xpcall, rawequal = rawequal, rawget = rawget,
            getmetatable = getmetatable, setmetatable = setmetatable, select = select,
            tonumber = tonumber, tostring = tostring, type = type,
            math = math, string = string, table = table, utf8 = utf8,
            require = function(name) return require_module(name) end,
        }
    end
    require_module = function(name)
        assert(type(name) == 'string' and sources[name], '未知工具模块')
        if loaded[name] ~= nil then return loaded[name] end
        local chunk = assert(load(sources[name], '@' .. name, 't', environment()))
        loaded[name] = assert(chunk(), '工具模块必须返回值')
        return loaded[name]
    end
    return function(module, export, args)
        local handlers = require_module(module)
        assert(type(handlers) == 'table' and type(handlers[export]) == 'function', '未知工具执行入口')
        return handlers[export](args, {await = function(name, value) return dispatch(name, value) end})
    end
end
"""


def execute(sources, request, call_id):
    lua = LuaRuntime(register_eval=False, register_builtins=False)

    def dispatch(name, arguments):
        if type(name) is not str:
            raise ValueError("宿主操作名必须是字符串")
        send({"kind": "operation", "call_id": call_id, "operation": name, "arguments": to_value(arguments)})
        response = receive()
        if response is None or set(response) != {"kind", "call_id", "result"} or response["kind"] != "response" or response["call_id"] != call_id:
            raise ValueError("宿主答复不属于当前调用")
        return lua.table_from(response["result"], recursive=True)

    run = lua.eval(INITIALIZE)(lua.table_from(sources), dispatch)
    target = request["executor"]
    result = run(target["module"], target["export"], lua.table_from(request["arguments"], recursive=True))
    return to_value(result)


def main():
    initialization = receive()
    if initialization is None or set(initialization) != {"kind", "modules"} or initialization["kind"] != "initialize":
        raise ValueError("缺少工具模块快照")
    sources = initialization["modules"]
    send({"kind": "ready"})
    while (message := receive()) is not None:
        if set(message) != {"kind", "call_id", "request"} or message["kind"] != "call":
            raise ValueError("工具调用帧无效")
        call_id = message["call_id"]
        result = execute(sources, message["request"], call_id)
        send({"kind": "result", "call_id": call_id, "result": result})
        acknowledgement = receive()
        if acknowledgement != {"kind": "acknowledge", "call_id": call_id}:
            raise ValueError("工具结算未确认")
        send({"kind": "settled", "call_id": call_id})
