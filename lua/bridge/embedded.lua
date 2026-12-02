local request = {}
local drivers = setmetatable({}, { __mode = "k" })
local Values

local function lua_yield(...)
    if drivers[coroutine.running()] then error({ code = "invalid_lua_yield" }, 0) end
    return coroutine.yield(...)
end

local function is_plain(value)
    return type(value) == "table" and getmetatable(value) == nil
end

-- 生成无元表的带类型数据；Python 不读取插件的原始表。
local function encode(value, ancestors, depth)
    if value == nil or rawequal(value, Values.null) then return { "null" } end
    local kind = type(value)
    if kind == "boolean" then return { "scalar", value } end
    if kind == "number" then
        assert(value > -math.huge and value < math.huge, "数值必须有限")
        return { "scalar", value }
    end
    if Values.is_text(value) then return { "scalar", value } end
    assert(is_plain(value), "仅接受结构化值与 UTF-8 字符串")
    assert(depth < 64 and not ancestors[value], "值嵌套过深或包含循环")
    local tag, copied = Values.table_kind(value), {}
    ancestors[value] = true
    for key, member in next, value do copied[key] = encode(member, ancestors, depth + 1) end
    ancestors[value] = nil
    return { tag, copied }
end

local function checked_encode(value)
    return encode(value, {}, 0)
end

local function await(operation, payload)
    if not drivers[coroutine.running()] or not coroutine.isyieldable() or not Values.is_text(operation) or operation == "" then
        error({ code = "invalid_host_request" }, 0)
    end
    local is_valid, encoded = pcall(checked_encode, payload)
    if not is_valid then error({ code = "invalid_host_request", detail = encoded }, 0) end
    local is_success, result = coroutine.yield(request, operation, encoded)
    if not is_success then error(result, 0) end
    return result
end

-- 清理报告保留失败项，忽略 Fiber 句柄等 VM 私有数据。
local function diagnostic(value, depth)
    if type(value) == "boolean" or Values.is_text(value) then return value end
    if type(value) == "number" and value > -math.huge and value < math.huge then return value end
    if not is_plain(value) or depth == 12 then return nil end
    local result = {}
    for key, member in next, value do
        if Values.is_text(key) or (math.type(key) == "integer" and key > 0) then
            result[key] = diagnostic(member, depth + 1)
        end
    end
    return result
end

local function failure(cause)
    local details = diagnostic(cause, 0)
    local code = type(details) == "table" and details.code
    if not Values.is_text(code) or code == "" then code = "lua_execution_failed" end
    local is_valid, encoded = pcall(checked_encode, details)
    return "failed", code, is_valid and encoded or checked_encode(nil)
end

-- Lua 始终拥有协程；仅经稳定标签将一次请求或结算交给宿主。
local function drive(callback, ...)
    local thread = coroutine.create(callback)
    drivers[thread] = true
    local initial = table.pack(...)
    return function(...)
        local resumed
        if initial then
            resumed, initial = table.pack(coroutine.resume(thread, table.unpack(initial, 1, initial.n))), nil
        else
            resumed = table.pack(coroutine.resume(thread, ...))
        end
        local is_success, value, name, payload = table.unpack(resumed, 1, 4)
        if not is_success then
            local _, cleanup = coroutine.close(thread)
            if not rawequal(cleanup, value) then
                value = { code = "lua_coroutine_close_failed", cause = value, cleanup = cleanup }
            end
            return failure(value)
        end
        if coroutine.status(thread) ~= "dead" then
            assert(rawequal(value, request), "驱动协程只能由宿主请求挂起")
            return "host", name, payload
        end
        local is_valid, result = pcall(checked_encode, value)
        if not is_valid then return failure({ code = "invalid_application_result", detail = result }) end
        return "done", result
    end
end

local function modules(sources)
    local loaded = {}
    local require_module
    local function environment()
        return {
            _VERSION = _VERSION, require = require_module,
            assert = assert, error = error, ipairs = ipairs, next = next, pairs = pairs,
            pcall = pcall, xpcall = xpcall, rawequal = rawequal, rawget = rawget,
            getmetatable = getmetatable, setmetatable = setmetatable, select = select,
            tonumber = tonumber, tostring = tostring, type = type,
            coroutine = {
                create = coroutine.create, resume = coroutine.resume, close = coroutine.close,
                running = coroutine.running, status = coroutine.status, isyieldable = coroutine.isyieldable,
                yield = lua_yield,
            },
            math = math, string = string, table = table, utf8 = utf8,
        }
    end
    require_module = function(name)
        assert(type(name) == "string", "Lua 模块名必须是字符串")
        if loaded[name] ~= nil then return loaded[name] end
        local source = assert(sources[name], "未知 Lua 模块：" .. name)
        local module = assert(load(source, "@" .. name, "t", environment()))
        loaded[name] = assert(module(), "模块必须返回值")
        return loaded[name]
    end
    return require_module, environment, loaded
end

local function assert_success(is_success, issue)
    if not is_success then error(issue, 0) end
end

return function(sources, source)
    local require_module, environment, loaded = modules(sources)
    Values = require_module("cordis.values")
    loaded["bridge.host"] = { await = await, null = Values.null, array = Values.array }
    local Loader = require_module("cordis.loader")
    local catalog = assert(load(source, "@catalog", "t", environment()))()
    local loader = Loader.new(catalog)
    local function get_service(ctx)
        local service = ctx:get("application")
        if type(service) ~= "function" then error({ code = "application_service_missing" }, 0) end
        return service
    end
    local function open(config)
        assert_success(loader:update(config))
        assert_success(loader:step())
        local is_turn_backend, issue = loader:run(function(ctx)
            get_service(ctx)
            return ctx:get("turn_backend") == true
        end)
        if issue then error(issue, 0) end
        return is_turn_backend
    end
    local function invoke(operation, input)
        local output, issue = loader:run(function(ctx) return get_service(ctx)(operation, input) end)
        if issue then error(issue, 0) end
        return output
    end
    return {
        open = function(config) return drive(open, config) end,
        invoke = function(operation, input) return drive(invoke, operation, input) end,
        permission = function(input) return drive(require_module("plugins.permission").normalize, input) end,
        close = function() return drive(function() assert_success(loader:close()) end) end,
        array = Values.array,
        null = Values.null,
    }
end
