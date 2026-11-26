local Values = require("cordis.values")

local Config = {}

local function check(condition, message)
    if not condition then error(message, 0) end
end

local function is_plain_table(value)
    return type(value) == "table" and getmetatable(value) == nil
end

local function is_name(value)
    return type(value) == "string" and value ~= ""
end

local function record(value, fields)
    check(is_plain_table(value), "需要普通记录表")
    if not fields then return end
    for key in pairs(value) do
        check(fields[key], "未知记录字段")
    end
end

local function sequence(value)
    check(is_plain_table(value), "需要连续列表")
    local count = 0
    for key in pairs(value) do
        check(math.type(key) == "integer" and key > 0, "列表索引必须为正整数")
        count = count + 1
    end
    check(count == #value, "列表不能有空洞")
    for index = 1, count do check(value[index] ~= nil, "列表不能有空洞") end
    return value
end

-- 配置快照不借用调用方的表，也不执行其元方法。
local function copy(value, ancestors)
    local kind = type(value)
    if kind == "nil" or kind == "string" or kind == "boolean" or rawequal(value, Values.null) then return value end
    if kind == "number" then
        check(value > -math.huge and value < math.huge, "配置数值必须有限")
        return value
    end
    check(is_plain_table(value), "配置只接受纯数据")
    ancestors = ancestors or {}
    check(not ancestors[value], "配置不能包含循环")
    ancestors[value] = true
    local result = {}
    for key, member in pairs(value) do
        check(is_name(key) or (math.type(key) == "integer" and key > 0), "配置键必须是非空字符串或正整数")
        result[key] = copy(member, ancestors)
    end
    ancestors[value] = nil
    if Values.is_marked_array(value) then return Values.array(result) end
    return result
end

local function equal(left, right)
    if rawequal(left, Values.null) or rawequal(right, Values.null) then return rawequal(left, right) end
    if type(left) == "table" and type(right) == "table" then
        if next(left) == nil and Values.is_marked_array(left) ~= Values.is_marked_array(right) then return false end
        for key, value in pairs(left) do
            if not equal(value, right[key]) then return false end
        end
        for key in pairs(right) do
            if left[key] == nil then return false end
        end
        return true
    end
    if left ~= right or math.type(left) ~= math.type(right) then return false end
    return left ~= 0 or 1 / left == 1 / right
end

local function validate(validator, config)
    if not validator then return end
    local thread = coroutine.create(validator)
    local is_success, is_valid, cause = coroutine.resume(thread, copy(config))
    if coroutine.status(thread) ~= "dead" then
        coroutine.close(thread)
        error("配置校验不能挂起", 0)
    end
    if not is_success then
        coroutine.close(thread)
        error(is_valid, 0)
    end
    if is_valid == true then return end
    if cause == nil then cause = "插件拒绝此配置" end
    error(cause, 0)
end

local plugin_fields = { setup = true, inject = true, validate = true }
local function entry(plugins, operation)
    local name = operation.plugin
    check(is_name(name), "插件名必须是非空字符串")
    local plugin = plugins[name]
    check(plugin ~= nil, "未知插件：" .. name)
    record(plugin, plugin_fields)
    check(type(plugin.setup) == "function", "插件缺少初始化函数")
    check(plugin.validate == nil or type(plugin.validate) == "function", "配置校验必须是函数")
    local inject = {}
    if plugin.inject ~= nil then
        record(plugin.inject)
        for key, value in pairs(plugin.inject) do
            check(is_name(key) and type(value) == "boolean", "依赖声明必须是服务名到布尔值的表")
            inject[key] = value
        end
    end
    return {
        id = operation.id, plugin = name, setup = plugin.setup, inject = inject,
        config = operation.config, validate = plugin.validate,
    }
end

local fields_by_operation = {
    add = { op = true, id = true, plugin = true, config = true, before = true },
    replace = { op = true, id = true, plugin = true, config = true },
    remove = { op = true, id = true },
}

local function index_of(entries, id)
    for index, item in ipairs(entries) do
        if item.id == id then return index end
    end
end

local function insertion_index(entries, before)
    if before == nil then return #entries + 1 end
    check(is_name(before), "插入锚点必须是非空字符串")
    local index = index_of(entries, before)
    check(index, "未知插入锚点：" .. before)
    return index
end

local function apply(entries, plugins, seen, operation, location)
    record(operation)
    local op, id = operation.op, operation.id
    local fields = fields_by_operation[op]
    check(fields, "覆盖操作必须是 add、replace 或 remove")
    record(operation, fields)
    check(is_name(id), "条目 ID 必须是非空字符串")
    check(not seen[id], "同一层重复操作条目：" .. id)
    seen[id] = true
    local index = index_of(entries, id)
    if op == "remove" then
        check(index, "未知条目：" .. id)
        table.remove(entries, index)
        return
    end
    local item = entry(plugins, operation)
    item.layer, item.index = location.layer, location.index
    if op == "add" then
        check(not index, "新增条目 ID 已存在：" .. id)
        table.insert(entries, insertion_index(entries, operation.before), item)
    else
        check(index, "未知条目：" .. id)
        entries[index] = item
    end
end

local function layer(entries, plugins, operations, location, name)
    location.layer, location.index = name, nil
    if operations == nil then return end
    local seen = {}
    for index, operation in ipairs(sequence(operations)) do
        location.index = index
        apply(entries, plugins, seen, operation, location)
    end
end

local function snapshot(entries, location)
    for _, item in ipairs(entries) do
        location.layer, location.index = item.layer, item.index
        item.config = copy(item.config)
        validate(item.validate, item.config)
        item.layer, item.index, item.validate = nil, nil, nil
    end
end

local request_fields = { profile = true, user_overlay = true, caller_overlay = true }
local profile_fields = { bundles = true, overlay = true }
local function compose(catalog, request, location)
    record(request, request_fields)
    check(is_name(request.profile), "profile 名必须是非空字符串")
    local profile = catalog.profiles[request.profile]
    check(profile ~= nil, "未知 profile：" .. request.profile)
    record(profile, profile_fields)
    local entries, used = {}, {}
    for _, name in ipairs(sequence(profile.bundles)) do
        check(is_name(name), "bundle 名必须是非空字符串")
        location.layer, location.index = "bundle:" .. name, nil
        check(not used[name], "重复 bundle：" .. name)
        used[name] = true
        local bundle = catalog.bundles[name]
        check(bundle ~= nil, "未知 bundle：" .. name)
        layer(entries, catalog.plugins, bundle, location, "bundle:" .. name)
    end
    layer(entries, catalog.plugins, profile.overlay, location, "profile:" .. request.profile)
    layer(entries, catalog.plugins, request.user_overlay, location, "user")
    layer(entries, catalog.plugins, request.caller_overlay, location, "caller")
    snapshot(entries, location)
    return entries
end

-- 候选编译不接触 Context；失败定位到配置层和覆盖行。
function Config.resolve(catalog, request)
    local location = { layer = "profile" }
    local is_success, result = pcall(compose, catalog, request, location)
    if not is_success then
        location.code, location.cause = "invalid_assembly", result
        return nil, location
    end
    return result
end

function Config.same(left, right)
    return right and left.plugin == right.plugin and left.setup == right.setup
        and equal(left.inject, right.inject) and equal(left.config, right.config)
end

function Config.activation_value(entry)
    return copy(entry.config)
end

function Config.check_catalog(catalog)
    record(catalog, { plugins = true, bundles = true, profiles = true })
    record(catalog.plugins)
    record(catalog.bundles)
    record(catalog.profiles)
end

return Config
