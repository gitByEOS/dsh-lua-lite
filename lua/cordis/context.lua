local methods = {}
local states = setmetatable({}, { __mode = "k" })
local follow_scope = {}

local function check_name(name)
    assert(type(name) == "string" and name ~= "", "服务名必须是非空字符串")
end

local function service_scope(state, name)
    return state.scopes[name] or state.root.services
end

local function is_closed(owner)
    return owner ~= nil and (owner.state == "failed" or owner.state == "disposed")
end

local function is_available(binding)
    return binding ~= nil and binding.state == "provided" and (not binding.owner or binding.owner.state == "active")
end

local function read_binding(state, name, binding)
    if not binding then return nil end
    local owner = state.owner
    if is_available(binding) or (owner and (owner.dependencies[name] == binding
        or (binding.owner == owner and binding.state == "provided"))) then
        return binding.value
    end
end

local function read_property(context, name)
    local state = states[context]
    if is_closed(state.owner) then return nil end
    local binding = state.view and state.view[name]
    if not state.view or binding == follow_scope then
        binding = service_scope(state, name)[name]
    end
    return read_binding(state, name, binding)
end

local metatable = {
    __index = function(context, name)
        return methods[name] or read_property(context, name)
    end,
    __newindex = function()
        error("Context 属性只读，请用 provide 提供服务", 2)
    end,
    __metatable = "Cordis Context",
}

local function create(state)
    local context = setmetatable({}, metatable)
    states[context] = state
    return context
end

local function inherit(parent, overrides)
    return setmetatable(overrides, { __index = parent })
end

-- 子 Context 沿用当前作用域及注入视图。
function methods:extend()
    return create(states[self])
end

-- 只替换指定服务的作用域；无标签的域永不合并。
function methods:isolate(name, label)
    check_name(name)
    assert(label == nil or type(label) == "string" or type(label) == "table", "隔离标签必须是字符串或表")
    local state = states[self]
    local scope = {}
    if label ~= nil then
        scope = state.root.labels[label] or scope
        state.root.labels[label] = scope
    end
    local view = state.view
    if view then view = inherit(view, { [name] = follow_scope }) end
    return create({
        root = state.root, scopes = inherit(state.scopes, { [name] = scope }),
        view = view, owner = state.owner, event_filter = state.event_filter,
    })
end

-- 派生事件接收者；nil 清除继承的监听器谓词。
function methods:with_event_filter(predicate)
    assert(predicate == nil or type(predicate) == "function", "事件谓词必须是函数或 nil")
    local state = states[self]
    return create({
        root = state.root, scopes = state.scopes, view = state.view, owner = state.owner, event_filter = predicate,
    })
end

-- 比较同名服务域，不要求服务已经提供，也不跨根。
function methods:shares_scope(other, name)
    check_name(name)
    local state, target = states[self], assert(states[other], "需要 Cordis Context")
    return state.root == target.root and rawequal(service_scope(state, name), service_scope(target, name))
end

-- 查询选中域；仅持有该实现的依赖者可在退场期间继续读取。
function methods:get(name)
    check_name(name)
    local state = states[self]
    if is_closed(state.owner) then return nil end
    return read_binding(state, name, service_scope(state, name)[name])
end

-- 服务归属当前 Fiber；返回可撤销的注册句柄。
function methods:provide(name, value)
    return require("cordis.fiber")._provide(states[self], name, value)
end

-- 将初始化返回的清理函数归属当前 Fiber。
function methods:effect(setup)
    return require("cordis.fiber")._effect(states[self], setup)
end

local Context = {}

-- 仅供 Cordis 内核使用；不公开 Context 的内部状态。
function Context._state(context)
    return assert(states[context], "需要 Cordis Context")
end

function Context._reserve(state, name, value)
    check_name(name)
    assert(value ~= nil, "服务实现不能为 nil")
    local scope = service_scope(state, name)
    if scope[name] ~= nil then error(("服务 %q 在当前作用域已提供"):format(name), 2) end
    local binding = { value = value, owner = state.owner, state = "provided", dependents = {} }
    scope[name] = binding
    return binding, function()
        scope[name] = nil
        binding.value = nil
        binding.owner = nil
    end
end

function Context._check_dependencies(dependencies)
    assert(type(dependencies) == "table", "依赖声明必须是服务名到布尔值的表")
    local copy = {}
    for name, is_required in next, dependencies do
        check_name(name)
        assert(type(is_required) == "boolean", "依赖声明值必须是布尔值")
        copy[name] = is_required
    end
    return copy
end

function Context._resolve(state, dependencies, owner)
    if is_closed(state.owner) then return nil, { code = "inactive_context" } end
    local view, missing = {}, {}
    for name, is_required in pairs(dependencies) do
        local binding = service_scope(state, name)[name]
        if is_available(binding) then
            view[name] = binding
        elseif is_required then
            missing[#missing + 1] = name
        end
    end
    if #missing > 0 then
        table.sort(missing)
        return nil, { code = "missing_required_services", names = missing }
    end
    return create({
        root = state.root, scopes = state.scopes, view = view, owner = owner, event_filter = state.event_filter,
    }), nil, view
end

-- 快照固定服务身份，不刷新，也不延长服务寿命。
function methods:resolve(dependencies)
    local view, issue = Context._resolve(states[self], Context._check_dependencies(dependencies), states[self].owner)
    return view, issue
end

-- 新根的默认域和所有标签域均不与其他根共享。
function Context.new()
    return create({ root = { services = {}, labels = {}, pending = {} }, scopes = {} })
end

return Context
