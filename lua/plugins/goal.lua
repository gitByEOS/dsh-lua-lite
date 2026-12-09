local host = require("bridge.host")
local Values = require("cordis.values")

local phases = { active = true, paused = true, blocked = true, complete = true }

local function fail(code)
    error({ code = code }, 0)
end

local function is_positive_integer(value)
    return type(value) == "number" and value >= 1 and value <= 9007199254740991 and math.floor(value) == value
end

local function clean_text(value, code, limit)
    if type(value) ~= "string" or value:find("\0", 1, true) or utf8.len(value) == nil then fail(code) end
    local text = value:match("^%s*(.-)%s*$")
    if text == "" or #text > limit then fail(code) end
    return text
end

local function is_kebab(value)
    if type(value) ~= "string" or not value:match("^[a-z][a-z0-9%-]*$") then return false end
    return not value:find("%-$") and not value:find("%-%-")
end

local function clean_reason(reason)
    if type(reason) ~= "table" or not is_kebab(reason.code) then fail("GOAL_INVALID_BLOCK_REASON") end
    return { code = reason.code, message = clean_text(reason.message, "GOAL_INVALID_BLOCK_REASON", 16384) }
end

local function copy_goal(goal)
    if type(goal) ~= "table" or type(goal.id) ~= "string" or goal.id == "" then fail("GOAL_STATE_CORRUPT") end
    if not is_positive_integer(goal.revision) or not phases[goal.phase] then fail("GOAL_STATE_CORRUPT") end
    if type(goal.objective) ~= "string" or goal.objective == "" then fail("GOAL_STATE_CORRUPT") end
    if not is_positive_integer(goal.max_goal_rounds) then fail("GOAL_STATE_CORRUPT") end
    local copy = {
        id = goal.id, revision = goal.revision, objective = goal.objective,
        phase = goal.phase, max_goal_rounds = goal.max_goal_rounds,
    }
    if goal.phase == "blocked" then
        copy.blocked_reason = clean_reason(goal.blocked_reason)
    elseif goal.blocked_reason ~= nil then
        fail("GOAL_STATE_CORRUPT")
    end
    return copy
end

local function same_reason(left, right)
    if left == nil or right == nil then return left == nil and right == nil end
    return left.code == right.code and left.message == right.message
end

local function same_definition(current, goal)
    return current.objective == goal.objective and current.max_goal_rounds == goal.max_goal_rounds
end

local function timestamps_ok(event)
    return type(event.created_at) == "number" and type(event.updated_at) == "number"
        and event.updated_at >= event.created_at
end

-- 回放只认日志里的快照和已进入步骤的目标轮，激活不参与折叠。
local function apply_change(state, event)
    if event.operation == "clear" then
        local cleared = event.cleared
        if not state.goal or type(cleared) ~= "table" or cleared.id ~= state.goal.id
            or cleared.revision ~= state.goal.revision + 1 or type(event.cleared_at) ~= "number"
            or event.cleared_at < state.updated_at then fail("GOAL_STATE_CORRUPT") end
        state.goal, state.rounds_started, state.created_at, state.updated_at = nil, 0, nil, nil
        return
    end
    local rounds_ok = event.rounds_started == 0 or is_positive_integer(event.rounds_started)
    if not timestamps_ok(event) or not rounds_ok then fail("GOAL_STATE_CORRUPT") end
    local goal = copy_goal(event.goal)
    if event.operation == "create" then
        if goal.revision ~= 1 or goal.phase ~= "active" or event.rounds_started ~= 0
            or (state.goal and state.goal.phase ~= "complete") or state.seen[goal.id] then
            fail("GOAL_STATE_CORRUPT")
        end
        state.seen[goal.id] = true
        state.goal, state.rounds_started = goal, 0
        state.created_at, state.updated_at = event.created_at, event.updated_at
        return
    end
    local current = state.goal
    if not current or goal.id ~= current.id or goal.revision ~= current.revision + 1
        or event.rounds_started ~= state.rounds_started or event.created_at ~= state.created_at
        or event.updated_at < state.updated_at then fail("GOAL_STATE_CORRUPT") end
    local operation, valid = event.operation, false
    if operation == "edit" then
        valid = goal.phase == current.phase and same_reason(goal.blocked_reason, current.blocked_reason)
    elseif operation == "pause" then
        valid = current.phase == "active" and goal.phase == "paused" and same_definition(current, goal)
    elseif operation == "resume" then
        valid = (current.phase == "active" or current.phase == "paused" or current.phase == "blocked")
            and goal.phase == "active" and same_definition(current, goal)
            and state.rounds_started < goal.max_goal_rounds
    elseif operation == "complete" then
        valid = current.phase ~= "complete" and goal.phase == "complete" and same_definition(current, goal)
    elseif operation == "blocked" then
        valid = current.phase == "active" and goal.phase == "blocked" and same_definition(current, goal)
    end
    if not valid then fail("GOAL_STATE_CORRUPT") end
    state.goal, state.rounds_started, state.updated_at = goal, event.rounds_started, event.updated_at
end

local function apply_round(state, event)
    local source = event.source
    local goal = state.goal
    if type(source) ~= "table" or source.kind ~= "goal" or not goal or goal.phase ~= "active"
        or source.goal_id ~= goal.id or source.revision ~= goal.revision
        or source.round ~= state.rounds_started + 1 or source.round > goal.max_goal_rounds then
        fail("GOAL_STATE_CORRUPT")
    end
    state.rounds_started = source.round
end

local function fold_events(events)
    local state = { goal = nil, rounds_started = 0, created_at = nil, updated_at = nil, seen = {} }
    for _, event in ipairs(events) do
        if event.kind == "goal/change" then apply_change(state, event)
        elseif event.kind == "goal/round" then apply_round(state, event) end
    end
    return state
end

local function goal_record(fields)
    local record = {
        id = fields.id, revision = fields.revision, objective = fields.objective,
        phase = fields.phase, max_goal_rounds = fields.max_goal_rounds,
    }
    if fields.phase == "blocked" then record.blocked_reason = clean_reason(fields.blocked_reason) end
    return record
end

return { inject = { session = true, agent = true }, setup = function(ctx, config)
    local default_max = 256
    if type(config) == "table" and config.default_max_goal_rounds ~= nil then
        default_max = config.default_max_goal_rounds
    end
    if not is_positive_integer(default_max) then fail("GOAL_INVALID_MAX_ROUNDS") end

    local known, armed = {}, {}
    local service = {}

    local function remember(session_id)
        known[session_id] = true
    end

    local function now()
        return host.await("turn.clock").monotonic_ns
    end

    local function next_time(state)
        local stamp = now()
        if state.updated_at and stamp < state.updated_at then return state.updated_at end
        return stamp
    end

    local function events_of(session_id)
        local history = ctx.session.history(session_id)
        return history and history.events or {}
    end

    local function live(session_id)
        local agent = ctx.agent:get(session_id)
        if type(agent) ~= "table" then fail("GOAL_AGENT_NOT_LIVE") end
        remember(session_id)
        return agent
    end

    local function folded(session_id)
        live(session_id)
        return fold_events(events_of(session_id))
    end

    local function project(session_id, state)
        if not state.goal then return nil end
        local goal = state.goal
        local view = {
            id = goal.id, revision = goal.revision, objective = goal.objective, phase = goal.phase,
            max_goal_rounds = goal.max_goal_rounds, rounds_started = state.rounds_started,
            created_at = state.created_at, updated_at = state.updated_at,
            activation = armed[session_id] and "armed" or "disarmed",
        }
        if goal.blocked_reason then
            view.blocked_reason = { code = goal.blocked_reason.code, message = goal.blocked_reason.message }
        end
        return Values.copy(view, 16)
    end

    local function require_current(state, ref)
        if not state.goal then fail("GOAL_NOT_FOUND") end
        if type(ref) ~= "table" or ref.id ~= state.goal.id or ref.revision ~= state.goal.revision then
            fail("GOAL_STALE_REVISION")
        end
        return state.goal
    end

    local function commit(turn, change, arm)
        ctx.session.event(turn, change.kind, change)
        armed[turn.session_id] = arm and true or nil
        remember(turn.session_id)
    end

    local function snapshot(turn, state, operation, record, arm)
        commit(turn, {
            kind = "goal/change", version = 1, operation = operation, goal = record,
            rounds_started = state.rounds_started, created_at = state.created_at, updated_at = next_time(state),
        }, arm)
        return project(turn.session_id, folded(turn.session_id))
    end

    function service:get(session_id)
        return project(session_id, folded(session_id))
    end

    function service:create(turn, request)
        local state = folded(turn.session_id)
        if state.goal and state.goal.phase ~= "complete" then fail("GOAL_ALREADY_EXISTS") end
        request = request or {}
        local max_rounds = default_max
        if request.max_goal_rounds ~= nil then
            if not is_positive_integer(request.max_goal_rounds) then fail("GOAL_INVALID_MAX_ROUNDS") end
            max_rounds = request.max_goal_rounds
        end
        local stamp = now()
        local record = goal_record({
            id = "goal-" .. host.await("turn.resource_id"), revision = 1,
            objective = clean_text(request.objective, "GOAL_INVALID_OBJECTIVE", 16384),
            phase = "active", max_goal_rounds = max_rounds,
        })
        -- 只有这次获准提交成功才武装；回放同一条日志不会走进这里。
        commit(turn, {
            kind = "goal/change", version = 1, operation = "create", goal = record,
            rounds_started = 0, created_at = stamp, updated_at = stamp,
        }, true)
        return project(turn.session_id, folded(turn.session_id))
    end

    function service:edit(turn, ref, request)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        request = request or {}
        local objective, max_rounds, changed = current.objective, current.max_goal_rounds, false
        if request.objective ~= nil then
            objective = clean_text(request.objective, "GOAL_INVALID_OBJECTIVE", 16384)
            changed = true
        end
        if request.max_goal_rounds ~= nil then
            if not is_positive_integer(request.max_goal_rounds) then fail("GOAL_INVALID_MAX_ROUNDS") end
            max_rounds, changed = request.max_goal_rounds, true
        end
        if not changed then fail("GOAL_INVALID_EDIT") end
        return snapshot(turn, state, "edit", goal_record({
            id = current.id, revision = current.revision + 1, objective = objective, phase = current.phase,
            max_goal_rounds = max_rounds, blocked_reason = current.blocked_reason,
        }), armed[turn.session_id] == true)
    end

    function service:pause(turn, ref)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        if current.phase ~= "active" then fail("GOAL_INVALID_TRANSITION") end
        return snapshot(turn, state, "pause", goal_record({
            id = current.id, revision = current.revision + 1, objective = current.objective,
            phase = "paused", max_goal_rounds = current.max_goal_rounds,
        }), false)
    end

    function service:resume(turn, ref)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        local resumable = current.phase == "active" or current.phase == "paused" or current.phase == "blocked"
        if not resumable or (current.phase == "active" and armed[turn.session_id]) then fail("GOAL_INVALID_TRANSITION") end
        if state.rounds_started >= current.max_goal_rounds then fail("GOAL_INVALID_TRANSITION") end
        return snapshot(turn, state, "resume", goal_record({
            id = current.id, revision = current.revision + 1, objective = current.objective,
            phase = "active", max_goal_rounds = current.max_goal_rounds,
        }), true)
    end

    function service:complete(turn, ref)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        if current.phase == "complete" then fail("GOAL_INVALID_TRANSITION") end
        local agent = ctx.agent:get(turn.session_id)
        local root_id = type(agent) == "table" and agent.root_session_id or turn.session_id
        if ctx.agent_team ~= nil and ctx.agent_team:has_open_task(root_id) then
            fail("GOAL_TEAM_UNFINISHED")
        end
        return snapshot(turn, state, "complete", goal_record({
            id = current.id, revision = current.revision + 1, objective = current.objective,
            phase = "complete", max_goal_rounds = current.max_goal_rounds,
        }), false)
    end

    function service:block(turn, ref, reason)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        if current.phase ~= "active" then fail("GOAL_INVALID_TRANSITION") end
        return snapshot(turn, state, "blocked", goal_record({
            id = current.id, revision = current.revision + 1, objective = current.objective,
            phase = "blocked", max_goal_rounds = current.max_goal_rounds, blocked_reason = clean_reason(reason),
        }), false)
    end

    function service:clear(turn, ref)
        local state = folded(turn.session_id)
        local current = require_current(state, ref)
        local tombstone = { id = current.id, revision = current.revision + 1 }
        commit(turn, {
            kind = "goal/change", version = 1, operation = "clear",
            cleared = tombstone, cleared_at = next_time(state),
        }, false)
        return Values.copy(tombstone, 8)
    end

    -- 进入步骤的目标来源才记一轮；人类消息和被拒绝的预留不走这里。
    function service:admit_round(turn, source)
        local state = folded(turn.session_id)
        local goal = state.goal
        if not goal or goal.phase ~= "active" then fail("GOAL_INVALID_TRANSITION") end
        if type(source) ~= "table" or source.goal_id ~= goal.id or source.revision ~= goal.revision then
            fail("GOAL_STALE_REVISION")
        end
        if source.round ~= state.rounds_started + 1 or source.round > goal.max_goal_rounds then
            fail("GOAL_INVALID_TRANSITION")
        end
        ctx.session.event(turn, "goal/round", { kind = "goal/round", source = {
            kind = "goal", goal_id = source.goal_id, revision = source.revision, round = source.round,
        } })
        remember(turn.session_id)
    end

    function service:disarm(session_id)
        live(session_id)
        armed[session_id] = nil
        return self:get(session_id)
    end

    function service:observe(edge, session_id)
        if edge ~= "agent/created" and edge ~= "restore" and edge ~= "fork" and edge ~= "new-process" then
            fail("GOAL_INVALID_TRANSITION")
        end
        self:disarm(session_id)
    end

    function service:unload()
        for session_id in pairs(known) do armed[session_id] = nil end
    end

    if ctx.effect and ctx.agent.watch_lifecycle then
        ctx:effect(function()
            return ctx.agent:watch_lifecycle(function(edge, session_id)
                service:observe(edge, session_id)
            end)
        end)
    end

    ctx:provide("goal", service)
    return function() service:unload() end
end }
