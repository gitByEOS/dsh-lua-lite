local Context = require("cordis.context")
local Fiber = require("cordis.fiber")

local null = {}
local Events = { null = null }
local registries = setmetatable({}, { __mode = "k" })
local claimed_handles = setmetatable({}, { __mode = "k" })

local function check_name(name)
    assert(type(name) == "string" and name ~= "", "事件名必须是非空字符串")
end

local function is_active(entry)
    return entry.callback ~= nil and entry.owner.state == "active"
end

-- 在调用接收者谓词前复制注册顺序，避免谓词修改注册表时漏项。
local function snapshot(context, name)
    check_name(name)
    local state = Context._state(context)
    local registry = registries[state.root]
    local entries = registry and registry[name]
    local candidates, selected = {}, {}
    if not entries then return selected end
    for _, entry in ipairs(entries) do
        if is_active(entry) then candidates[#candidates + 1] = entry end
    end
    local predicate = state.event_filter
    if not predicate then return candidates end
    for _, entry in ipairs(candidates) do
        if entry.is_global or (is_active(entry) and predicate(context, entry.context)) then
            selected[#selected + 1] = entry
        end
    end
    return selected
end

local function next_listener(entries)
    local index = 0
    return function()
        local entry
        repeat
            index = index + 1
            entry = entries[index]
        until not entry or is_active(entry)
        return entry and entry.callback
    end
end

-- 同一回调可重复注册，每个注销句柄只移除自己的注册项。
local function install(state, name, entry, is_prepend)
    local registry = registries[state.root] or {}
    registries[state.root] = registry
    local entries = registry[name] or {}
    registry[name] = entries
    table.insert(entries, is_prepend and 1 or #entries + 1, entry)
    return function()
        if not entry.callback then return end
        entry.callback = nil
        for index, candidate in ipairs(entries) do
            if candidate == entry then
                table.remove(entries, index)
                break
            end
        end
        if #entries == 0 then registry[name] = nil end
    end
end

-- 注册归属当前 Fiber；撤销先封住准入，即使效果回收需要延期。
function Events.on(context, name, callback, options)
    check_name(name)
    assert(type(callback) == "function", "监听器必须是函数")
    assert(options == nil or type(options) == "table", "监听选项必须是表")
    options = options or {}
    assert(options.global == nil or type(options.global) == "boolean", "global 必须是布尔值")
    assert(options.prepend == nil or type(options.prepend) == "boolean", "prepend 必须是布尔值")
    local state = Context._state(context)
    local entry = { callback = callback, owner = Fiber.of(context), context = context, is_global = options.global }
    local remove
    local dispose, issue = context:effect(function()
        remove = install(state, name, entry, options.prepend)
        return remove
    end)
    if not dispose then return nil, issue end
    return function()
        remove()
        return dispose()
    end, issue
end

local function is_bailed(value)
    return value ~= nil and value ~= false and not rawequal(value, null)
end

-- 同步调用，不读取或驱动回调返回的协程。
function Events.emit(context, name, ...)
    for callback in next_listener(snapshot(context, name)) do callback(...) end
end

-- 同步使用首个有效值，协程句柄本身也是有效值。
function Events.bail(context, name, ...)
    for callback in next_listener(snapshot(context, name)) do
        local value = callback(...)
        if is_bailed(value) then return value end
    end
end

local function resume(thread)
    if coroutine.status(thread) ~= "suspended" then return "failed", { code = "event_invalid_handle" } end
    local is_success, value = coroutine.resume(thread)
    if not is_success then
        -- 关闭错误线程以结算待关闭变量；错误原因保留首次失败值。
        coroutine.close(thread)
        return "failed", value
    end
    if coroutine.status(thread) == "dead" then return "settled", value end
    return "pending"
end

local function start(callback, arguments)
    local thread = coroutine.create(function() return callback(table.unpack(arguments, 1, arguments.n)) end)
    claimed_handles[thread] = true
    return { phase = "listener", thread = thread }
end

-- 每项最多交接一个协程句柄；不能共享同一线程的驱动权。
local function step(job)
    local state, value = resume(job.thread)
    if state ~= "settled" or job.phase ~= "listener" or type(value) ~= "thread" then return state, value end
    if claimed_handles[value] or coroutine.status(value) ~= "suspended" then
        return "failed", { code = "event_invalid_handle" }
    end
    claimed_handles[value] = true
    job.phase, job.thread = "handle", value
    return resume(value)
end

-- 完成当前监听器（含返回的句柄）后才准入下一项。
function Events.serial(context, name, ...)
    local arguments = table.pack(...)
    for callback in next_listener(snapshot(context, name)) do
        local job = start(callback, arguments)
        local state, value
        repeat state, value = step(job) until state ~= "pending"
        if state == "failed" then error(value, 0) end
        if is_bailed(value) then return value end
    end
end

-- 按注册顺序启动；每轮只恢复一次未结算项，全部结束后报告失败。
function Events.parallel(context, name, ...)
    local arguments = table.pack(...)
    local jobs, waiting = {}, {}
    local function advance(job)
        job.state, job.value = step(job)
        if job.state == "pending" then waiting[#waiting + 1] = job end
    end
    for callback in next_listener(snapshot(context, name)) do
        local job = start(callback, arguments)
        jobs[#jobs + 1] = job
        advance(job)
    end
    while #waiting > 0 do
        local round = waiting
        waiting = {}
        for _, job in ipairs(round) do advance(job) end
    end
    local failures = { n = 0 }
    for _, job in ipairs(jobs) do
        if job.state == "failed" then
            failures.n = failures.n + 1
            failures[failures.n] = job.value
        end
    end
    if failures.n > 0 then error({ code = "event_parallel_failed", name = name, failures = failures }, 0) end
end

-- 最后一个实参是内层回调；每个监听器只能推进一次。
function Events.waterfall(context, name, ...)
    local select_listener, arguments = next_listener(snapshot(context, name)), table.pack(...)
    local inner = arguments[arguments.n]
    assert(type(inner) == "function", "waterfall 最后一个参数必须是内层函数")
    local function dispatch()
        local callback = select_listener()
        if not callback then return inner() end
        local is_called = false
        arguments[arguments.n] = function()
            assert(not is_called, "next 只能调用一次")
            is_called = true
            return dispatch()
        end
        return callback(table.unpack(arguments, 1, arguments.n))
    end
    return dispatch()
end

return Events
