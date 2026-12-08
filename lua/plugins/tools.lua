local Fiber = require("cordis.fiber")
local Values = require("cordis.values")

local descriptor_fields = { name = true, description = true, input_schema = true, output_schema = true,
    executor = true, is_concurrency_safe = true }
local executor_fields = { kind = true, module = true, export = true }
local identifier = "^[A-Za-z_][A-Za-z0-9_]*$"

local function fail(code, detail)
    error({ code = code, detail = detail }, 0)
end

local function is_tool_name(name)
    return type(name) == "string" and #name <= 64 and name:match("^[A-Za-z0-9_-]+$") ~= nil
end

local function is_module_name(name)
    if type(name) ~= "string" or name == "" then return false end
    for segment in (name .. "."):gmatch("(.-)%.") do
        if not segment:match(identifier) then return false end
    end
    return true
end

local function check_record(value, fields)
    assert(type(value) == "table" and getmetatable(value) == nil and Values.table_kind(value) == "record", "需要记录表")
    for key in pairs(value) do assert(fields[key], "未知声明字段：" .. key) end
end

local function check_schema(schema)
    assert(type(schema) == "table" and getmetatable(schema) == nil and Values.table_kind(schema) == "record", "声明必须是记录表")
end

local function normalize(definition)
    -- 预留桥接列表所需的一层深度。
    local descriptor = Values.copy(definition, 63)
    check_record(descriptor, descriptor_fields)
    assert(is_tool_name(descriptor.name), "无效工具名称")
    assert(descriptor.is_concurrency_safe == nil or type(descriptor.is_concurrency_safe) == "boolean",
        "工具并发声明必须是布尔值")
    local description = descriptor.description
    assert(type(description) == "string" and description:find("%S"), "工具描述不能为空")
    check_schema(descriptor.input_schema)
    assert(descriptor.input_schema.type == "object", "输入声明的根类型必须是 object")
    if descriptor.output_schema ~= nil then check_schema(descriptor.output_schema) end
    local executor = descriptor.executor
    check_record(executor, executor_fields)
    if executor.kind == "lua" then
        assert(executor.module == nil and executor.export == nil, "Lua处理器不能声明worker导出")
    else
        assert(executor.kind == nil, "无效工具执行后端")
        assert(is_module_name(executor.module), "无效执行模块名")
        assert(type(executor.export) == "string" and executor.export:match(identifier), "无效执行导出名")
    end
    return descriptor
end

local function is_visible(entry)
    return entry ~= nil and entry.owner.state == "active"
end

return { setup = function(ctx)
    local registry, entries = {}, {}

    local function check_access(caller)
        if not ctx:shares_scope(caller, "tools") or caller:get("tools") ~= registry then
            fail("tool_registry_unavailable")
        end
    end

    function registry:register(caller, definition, handler)
        check_access(caller)
        local owner = Fiber.of(caller)
        if not owner or (owner.state ~= "loading" and owner.state ~= "active") then
            fail("tool_registration_requires_fiber")
        end
        local is_valid, descriptor = pcall(normalize, definition)
        if not is_valid then fail("invalid_tool_definition", descriptor) end
        if (descriptor.executor.kind == "lua" and type(handler) ~= "function")
            or (descriptor.executor.kind ~= "lua" and handler ~= nil) then fail("invalid_tool_handler") end
        local name = descriptor.name
        if entries[name] then fail("tool_already_registered", name) end
        local entry = { owner = owner, descriptor = descriptor, handler = handler }
        local function remove()
            if entries[name] == entry then entries[name] = nil end
        end
        local dispose = caller:effect(function()
            entries[name] = entry
            return remove
        end)
        return function()
            remove()
            return dispose()
        end
    end

    function registry:get(caller, name)
        check_access(caller)
        local entry = entries[name]
        if is_visible(entry) then return Values.copy(entry.descriptor, 63) end
    end

    function registry:list(caller)
        check_access(caller)
        local names, descriptors = {}, Values.array()
        for name, entry in pairs(entries) do
            if is_visible(entry) then names[#names + 1] = name end
        end
        table.sort(names)
        for index, name in ipairs(names) do descriptors[index] = Values.copy(entries[name].descriptor, 63) end
        return descriptors
    end

    function registry:execute(caller, turn, call)
        check_access(caller)
        local entry = entries[call.name]
        if not is_visible(entry) or type(entry.handler) ~= "function" then fail("unknown_native_tool") end
        return entry.handler(turn, call)
    end

    ctx:provide("tools", registry)
end }
