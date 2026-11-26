local Config = require("cordis.loader_config")
local Context = require("cordis.context")
local Fiber = require("cordis.fiber")

local Loader, methods = {}, {}
local states = setmetatable({}, { __mode = "k" })
local lease_type = {
    __close = function(lease) lease.state.operations = lease.state.operations - 1 end,
}
local handle_type = {
    __index = methods,
    __newindex = function() error("Loader 句柄只读", 2) end,
    __metatable = "Cordis Loader",
}

local function index_by_id(entries)
    local by_id = {}
    for _, entry in ipairs(entries) do by_id[entry.id] = entry end
    return by_id
end

local function dispose(entries, is_retiring)
    local failures = {}
    for index = #entries, 1, -1 do
        local entry = entries[index]
        if is_retiring(entry) then
            local settled, issue = entry.fiber:dispose()
            assert(settled, "Loader 必须独立驱动根生命周期")
            if issue then failures[#failures + 1] = { id = entry.id, cause = issue } end
        end
    end
    return failures
end

local function keep_active(entries)
    local active = {}
    for _, entry in ipairs(entries) do
        if entry.fiber.state == "active" then active[#active + 1] = entry end
    end
    return active
end

local function retire_changed(previous, candidate)
    local by_id = index_by_id(candidate)
    return dispose(previous, function(entry) return not Config.same(entry, by_id[entry.id]) end)
end

local function unready(context, entries)
    local blocked = {}
    for _, entry in ipairs(entries) do
        if entry.fiber.state ~= "active" then
            local _, issue = context:resolve(entry.inject)
            blocked[#blocked + 1] = { id = entry.id, state = entry.fiber.state, names = issue and issue.names or {} }
        end
    end
    if #blocked > 0 then return { code = "assembly_not_ready", entries = blocked } end
end

local function activate(context, candidate, survivors, started)
    local kept = index_by_id(survivors)
    for _, entry in ipairs(candidate) do
        local previous = kept[entry.id]
        if previous then
            entry.fiber = previous.fiber
        else
            local fiber, issue = Fiber.new(context, entry.inject, function(ctx)
                return entry.setup(ctx, Config.activation_value(entry))
            end)
            entry.fiber = fiber
            started[#started + 1] = entry
            if issue then return { code = "assembly_activation_failed", trigger_id = entry.id, cause = issue } end
        end
    end
    return unready(context, candidate)
end

local function install(state, candidate)
    local failures = retire_changed(state.active, candidate)
    state.active = keep_active(state.active)
    if #failures > 0 then return { code = "assembly_retirement_failed", cleanup_failures = failures } end

    local started = {}
    local issue = activate(state.context, candidate, state.active, started)
    if issue then
        issue.cleanup_failures = dispose(started, function() return true end)
        state.active = keep_active(state.active)
        return issue
    end
    state.active = candidate
end

-- 每个 Loader 独占一个根；目录只提供受信 Lua 声明，不解析路径。
function Loader.new(catalog)
    Config.check_catalog(catalog)
    local loader = setmetatable({}, handle_type)
    states[loader] = { catalog = catalog, context = Context.new(), state = "unavailable", operations = 0, active = {} }
    return loader
end

local function with_lease(state, callback, ...)
    state.operations = state.operations + 1
    local _ <close> = setmetatable({ state = state }, lease_type)
    return pcall(callback, state.context, ...)
end

local function is_closing(state)
    return state == "closing" or state == "disposing" or state == "closed"
end

-- 先收回租约再重抛，避免错误协程等待 close 时仍占用旧代。
function methods:run(callback, ...)
    local state = states[self]
    if state.state == "unavailable" then return nil, { code = "assembly_unavailable", cause = state.issue } end
    if is_closing(state.state) then return nil, { code = "assembly_closed" } end
    if state.state ~= "ready" then return nil, { code = "update_in_progress" } end
    assert(type(callback) == "function", "操作必须是函数")
    local result = table.pack(with_lease(state, callback, ...))
    if not result[1] then error(result[2], 0) end
    return table.unpack(result, 2, result.n)
end

-- 预检完成才关闭准入；进度由调用方显式推进。
function methods:update(request)
    local state = states[self]
    if is_closing(state.state) then return nil, { code = "assembly_closed" } end
    if state.state ~= "ready" and state.state ~= "unavailable" then return nil, { code = "update_in_progress" } end
    local previous = state.state
    state.state = "validating"
    local candidate, issue = Config.resolve(state.catalog, request)
    if not candidate then
        state.state = previous
        return nil, issue
    end
    state.state, state.candidate = "draining", candidate
    return true
end

-- 未排空时立即返回；开始修改后，挂起的 Fiber 仍由本次调用驱动。
function methods:step()
    local state = states[self]
    if state.state == "applying" or state.state == "validating" then return nil, { code = "update_in_progress" } end
    if state.state ~= "draining" then return nil, { code = "no_pending_update" } end
    if state.operations > 0 then return false, { code = "operations_pending", count = state.operations } end
    state.state = "applying"
    local issue = install(state, state.candidate)
    state.candidate, state.issue = nil, issue
    state.state = issue and "unavailable" or "ready"
    if issue then return nil, issue end
    return true
end

-- 关闭不等待自己的租约；调用方排空后由同一次关闭流程继续驱动清理。
function methods:close()
    local state = states[self]
    if state.state == "closed" then
        if state.close_issue then return nil, state.close_issue end
        return true
    end
    if state.state == "validating" or state.state == "applying" or state.state == "disposing" then
        return nil, { code = "update_in_progress" }
    end
    state.state, state.candidate = "closing", nil
    if state.operations > 0 then return false, { code = "operations_pending", count = state.operations } end
    state.state = "disposing"
    local failures = dispose(state.active, function() return true end)
    state.state, state.active = "closed", {}
    if #failures > 0 then
        state.close_issue = { code = "assembly_close_failed", cleanup_failures = failures }
        return nil, state.close_issue
    end
    return true
end

return Loader
