local host = require("bridge.host")
local Values = require("cordis.values")

local statuses = { pending = true, in_progress = true, completed = true }

local function fail(code) error({ code = code }, 0) end

local function is_kind(value, kind)
    if type(value) ~= "table" or getmetatable(value) ~= nil then return false end
    local is_valid, actual = pcall(Values.table_kind, value)
    return is_valid and actual == kind
end

local function is_content(value)
    return Values.is_text(value) and not value:find("\0", 1, true) and value:find("%S") ~= nil
end

-- 只接受加载时已经给出的布尔，不把缺省当成 false 或 true。
local function read_parallel(config)
    if type(config) ~= "table" or getmetatable(config) ~= nil then return nil end
    if type(config.allowParallelInProgress) ~= "boolean" then return nil end
    return config.allowParallelInProgress
end

local function validate_item(item, seen)
    if not is_kind(item, "record") then fail("invalid_todo_arguments") end
    for key in pairs(item) do
        if key ~= "content" and key ~= "status" then fail("invalid_todo_arguments") end
    end
    local content, status = item.content, item.status
    if not is_content(content) or seen[content] or statuses[status] ~= true then fail("invalid_todo_arguments") end
    seen[content] = true
    return content, status
end

local function validate_request(arguments, allow_parallel)
    if not is_kind(arguments, "record") then fail("invalid_todo_arguments") end
    for key in pairs(arguments) do
        if key ~= "todos" then fail("invalid_todo_arguments") end
    end
    if not is_kind(arguments.todos, "array") then fail("invalid_todo_arguments") end
    local seen, active, snapshot = {}, 0, host.array()
    for _, item in ipairs(arguments.todos) do
        local content, status = validate_item(item, seen)
        if status == "in_progress" then active = active + 1 end
        snapshot[#snapshot + 1] = { content = content, status = status }
    end
    if not allow_parallel and active > 1 then fail("invalid_todo_arguments") end
    return snapshot
end

local function count_statuses(snapshot)
    local counts = { pending = 0, in_progress = 0, completed = 0 }
    for _, item in ipairs(snapshot) do counts[item.status] = counts[item.status] + 1 end
    return counts
end

-- 当前清单只取该会话日志里最后一条 todo/write，不另存一份。
local function latest(events)
    local todos
    if type(events) == "table" then
        for _, event in ipairs(events) do
            if type(event) == "table" and event.kind == "todo/write" then todos = event.todos end
        end
    end
    if todos == nil then return host.array() end
    return Values.copy(todos, 8)
end

local function require_owner(ctx, session_id)
    if type(session_id) ~= "string" or session_id == "" then fail("todo_agent_required") end
    local is_found, agent = pcall(ctx.agent.require_agent, ctx.agent, session_id)
    if is_found and type(agent) == "table" and agent.session_id == session_id then return end
    if not is_found and (type(agent) ~= "table" or agent.code ~= "agent_not_found") then error(agent, 0) end
    fail("todo_agent_required")
end

return {
    validate = function(config)
        if read_parallel(config) == nil then return false, "allowParallelInProgress 必须是布尔值" end
        return true
    end,
    inject = { session = true, agent = true },
    setup = function(ctx, config)
        local allow_parallel = read_parallel(config)
        if allow_parallel == nil then fail("invalid_todo_config") end
        local service = {}

        function service:write(turn, call)
            if type(turn) ~= "table" then fail("todo_agent_required") end
            require_owner(ctx, turn.session_id)
            local arguments = type(call) == "table" and call.arguments or nil
            local snapshot = validate_request(arguments, allow_parallel)
            host.await("turn.frame", ctx.session.event(turn, "todo/write", { todos = snapshot }))
            return { state = "succeeded", value = count_statuses(snapshot) }
        end

        function service:current(session_id)
            require_owner(ctx, session_id)
            return latest(ctx.session.raw_events(session_id))
        end

        ctx:provide("todo", service)
    end,
}
