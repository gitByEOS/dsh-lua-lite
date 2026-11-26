local Context = require("cordis.context")

local Fiber, methods = {}, {}
local fibers = setmetatable({}, { __mode = "k" })
local handle_type = {
    __index = function(handle, key)
        if key == "state" then return fibers[handle].state end
        return methods[key]
    end,
    __newindex = function() error("Fiber 句柄只读", 2) end,
    __metatable = "Cordis Fiber",
}

local function record(operation, fiber, phase, cause)
    local failures = operation.failures
    failures[#failures + 1] = { fiber = fiber and fiber.handle, phase = phase, cause = cause }
end

local function remove(list, item)
    for index, candidate in ipairs(list) do
        if candidate == item then
            table.remove(list, index)
            return
        end
    end
end

local function own(fiber, cleanup)
    local entry = { state = "owned", cleanup = cleanup }
    if fiber then table.insert(fiber.effects, entry) end
    return entry
end

local function clean(operation, fiber, entry)
    if entry.state == "released" then return end
    entry.state = "cleaning"
    local is_success, cause = pcall(entry.cleanup)
    entry.state, entry.cleanup = "released", nil
    if not is_success then record(operation, fiber, "cleanup", cause) end
end

local function stop(operation, fiber)
    for index = #fiber.effects, 1, -1 do
        clean(operation, fiber, table.remove(fiber.effects))
    end
    for name, binding in pairs(fiber.dependencies) do
        binding.dependents[fiber] = nil
        fiber.dependencies[name] = nil
    end
    if fiber.parent then fiber.parent.children[fiber] = nil end
    fiber.state = fiber.final_state
    fiber.parent, fiber.context, fiber.setup, fiber.inject = nil, nil, nil, nil
end

-- 先封住整个退场分支的准入，再按依赖逆序执行清理。
local function retire(operation, fiber, final_state)
    if fiber.state == "disposed" or fiber.state == "failed" then return end
    if final_state == "failed" then fiber.final_state = final_state end
    if fiber.state == "stopping" then return end
    if fiber.state == "pending" then remove(fiber.root.pending, fiber) end
    fiber.state = "stopping"
    for child in pairs(fiber.children) do retire(operation, child) end
    for binding in pairs(fiber.provisions) do
        for dependent in pairs(binding.dependents) do retire(operation, dependent) end
    end
    table.insert(operation.jobs, function() stop(operation, fiber) end)
end

local function initialize(operation, fiber, phase, setup, ...)
    local is_success, cleanup = pcall(setup, ...)
    if is_success and (cleanup == nil or type(cleanup) == "function") then
        return true, cleanup
    end
    if is_success then cleanup = "初始化只能返回清理函数或 nil" end
    record(operation, fiber, phase, cleanup)
    retire(operation, fiber, "failed")
    return false
end

local function start(operation, fiber, context, bindings)
    fiber.state, fiber.dependencies = "loading", bindings
    for _, binding in pairs(bindings) do binding.dependents[fiber] = true end
    local _, cleanup = initialize(operation, fiber, "setup", fiber.setup, context)
    if cleanup then own(fiber, cleanup) end
    if fiber.state == "loading" then fiber.state = "active" end
    fiber.context, fiber.setup, fiber.inject = nil, nil, nil
end

local function start_next(root, operation)
    for index, fiber in ipairs(root.pending) do
        local context, _, bindings = Context._resolve(fiber.context, fiber.inject, fiber)
        if context then
            table.remove(root.pending, index)
            start(operation, fiber, context, bindings)
            return true
        end
    end
    return false
end

local function drain(root, operation)
    repeat
        local index = 1
        while index <= #operation.jobs do
            operation.jobs[index]()
            index = index + 1
        end
        operation.jobs = {}
    until not start_next(root, operation)
end

-- 同根只有一个驱动协程；同线程重入合并到外层操作，不等待自己。
local function run(root, action)
    local thread = coroutine.running()
    local current = root.operation
    if current then
        assert(current.thread == thread, "同根 Fiber 正在另一协程结算")
        return action(current, false)
    end
    local operation = { thread = thread, jobs = {}, failures = {} }
    root.operation = operation
    local is_success, result = pcall(action, operation, true)
    drain(root, operation)
    root.operation = nil
    if not is_success then error(result, 0) end
    if #operation.failures > 0 then
        return result, { code = "fiber_lifecycle_failed", failures = operation.failures }
    end
    return result
end

local function require_registration(fiber)
    assert(fiber and (fiber.state == "loading" or fiber.state == "active"), "仅在活跃或启动中的 Fiber 可注册")
end

local function disposer(root, fiber, entry, prepare)
    return function()
        return run(root, function(operation, is_outer)
            if entry.state == "released" then return true end
            if entry.state == "owned" then
                entry.state = "queued"
                if prepare then prepare(operation) end
                table.insert(operation.jobs, function()
                    if fiber then remove(fiber.effects, entry) end
                    clean(operation, fiber, entry)
                end)
            end
            return is_outer
        end)
    end
end

-- 新 Fiber 等待当前作用域的必需依赖；当前 Context 的 Fiber 为所有者。
function Fiber.new(context, dependencies, setup)
    local state = Context._state(context)
    local inject = Context._check_dependencies(dependencies)
    assert(type(setup) == "function", "Fiber 初始化必须是函数")
    return run(state.root, function()
        local parent = state.owner
        if parent then require_registration(parent) end
        local handle = setmetatable({}, handle_type)
        local fiber = {
            handle = handle, root = state.root, context = state, parent = parent, inject = inject, setup = setup,
            state = "pending", final_state = "disposed", effects = {}, provisions = {}, dependencies = {}, children = {},
        }
        fibers[handle] = fiber
        if parent then parent.children[fiber] = true end
        table.insert(state.root.pending, fiber)
        return handle
    end)
end

-- 返回 Context 所属 Fiber；无所有者的 Context 返回 nil。
function Fiber.of(context)
    local owner = Context._state(context).owner
    return owner and owner.handle
end

-- 完成时返回 true；重入卸载只受理，返回 false。
function methods:dispose()
    local fiber = assert(fibers[self], "需要 Cordis Fiber")
    return run(fiber.root, function(operation, is_outer)
        if fiber.state == "disposed" or fiber.state == "failed" then return true end
        retire(operation, fiber)
        return is_outer
    end)
end

function Fiber._provide(state, name, value)
    return run(state.root, function()
        local fiber = state.owner
        if fiber then require_registration(fiber) end
        local binding, release = Context._reserve(state, name, value)
        if fiber then fiber.provisions[binding] = true end
        local entry = own(fiber, function()
            binding.state = "released"
            release()
            if fiber then fiber.provisions[binding] = nil end
        end)
        return disposer(state.root, fiber, entry, function(operation)
            binding.state = "retiring"
            for dependent in pairs(binding.dependents) do retire(operation, dependent) end
        end)
    end)
end

function Fiber._effect(state, setup)
    return run(state.root, function(operation)
        local fiber = state.owner
        require_registration(fiber)
        assert(type(setup) == "function", "效果初始化必须是函数")
        local is_success, cleanup = initialize(operation, fiber, "effect", setup)
        if not is_success then return nil end
        if not cleanup then return function() return true end end
        return disposer(state.root, fiber, own(fiber, cleanup))
    end)
end

return Fiber
