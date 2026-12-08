local host = require("bridge.host")

local actions = { edit = true, pause = true, resume = true, complete = true, blocked = true }
local weak_reasons = {
    ["难度"] = true, ["太难"] = true, ["很难"] = true, ["困难"] = true,
    ["不确定"] = true, ["不确定性"] = true, ["还有活可干"] = true, ["还有活"] = true, ["还有工作可做"] = true,
    ["difficulty"] = true, ["uncertainty"] = true, ["useful remaining work"] = true,
    ["too difficult"] = true, ["remaining work"] = true, ["there is still work to do"] = true,
    ["more work remains"] = true,
}

local function fail(code)
    error({ code = code }, 0)
end

local function is_positive_integer(value)
    return type(value) == "number" and value >= 1 and value <= 9007199254740991 and math.floor(value) == value
end

local function threshold_of(config)
    local value = 3
    if type(config) == "table" and config.blocked_after_consecutive_rounds ~= nil then
        value = config.blocked_after_consecutive_rounds
    end
    if not is_positive_integer(value) then fail("GOAL_INVALID_BLOCK_THRESHOLD") end
    return value
end

local function normalized_reason(text)
    return (text:match("^%s*(.-)%s*$"):lower():gsub("%s+", " "))
end

local function is_subagent(turn)
    return type(turn) ~= "table" or turn.origin == "subagent" or turn.depth ~= 0
        or turn.session_id == nil or turn.session_id ~= turn.root_session_id
end

local function is_direct_human(turn)
    return not is_subagent(turn) and turn.input_source == "user"
end

local function is_matching_round(turn, goal)
    local round = type(turn) == "table" and turn.goal_round or nil
    return not is_subagent(turn) and turn.input_source == "goal" and type(round) == "table"
        and round.id == goal.id and round.revision == goal.revision and round.round == goal.rounds_started
end

local function require_human(turn)
    if not is_direct_human(turn) then fail("GOAL_TOOL_AUTHORITY_REQUIRED") end
end

local function authority(turn, goal)
    if is_direct_human(turn) then return "human" end
    if goal and is_matching_round(turn, goal) then return "round" end
    fail("GOAL_TOOL_AUTHORITY_REQUIRED")
end

local function ref_of(args)
    if type(args.goal_id) ~= "string" or args.goal_id == "" or not is_positive_integer(args.revision) then
        fail("GOAL_TOOL_INVALID_UPDATE")
    end
    return { id = args.goal_id, revision = args.revision }
end

local function present(goal)
    if not goal then return { goal = host.null } end
    local body = {
        id = goal.id, revision = goal.revision, objective = goal.objective, phase = goal.phase,
        rounds_started = goal.rounds_started, max_goal_rounds = goal.max_goal_rounds,
    }
    if goal.blocked_reason then
        body.blocked_reason = { code = goal.blocked_reason.code, message = goal.blocked_reason.message }
    end
    return { goal = body, activation = goal.activation }
end

local function succeeded(goal)
    return { state = "succeeded", value = present(goal) }
end

return { inject = { tools = true, goal = true }, setup = function(ctx, config)
    local threshold = threshold_of(config)
    local text = { type = "string", minLength = 1, maxLength = 16384 }
    local rounds = { type = "integer", minimum = 1 }
    local identifier = { type = "string", minLength = 1, maxLength = 128 }

    ctx.tools:register(ctx, {
        name = "get_goal", description = "读取当前会话目标，包含后续更新要用的 id 与 revision",
        input_schema = { type = "object", additionalProperties = false, properties = {} },
        executor = { kind = "lua" },
    }, function(turn) return succeeded(ctx.goal:get(turn.session_id)) end)

    ctx.tools:register(ctx, {
        name = "create_goal", description = "为根会话当前轮的直接人类请求创建一个长期目标；省略轮次上限时使用 256",
        input_schema = { type = "object", additionalProperties = false, required = host.array({ "objective" }),
            properties = { objective = text, max_goal_rounds = rounds } },
        executor = { kind = "lua" },
    }, function(turn, call)
        require_human(turn)
        local args = call.arguments or {}
        local request = { objective = args.objective }
        if args.max_goal_rounds ~= nil and not rawequal(args.max_goal_rounds, host.null) then
            request.max_goal_rounds = args.max_goal_rounds
        end
        return succeeded(ctx.goal:create(turn, request))
    end)

    ctx.tools:register(ctx, {
        name = "update_goal", description = "按 id 与 revision 更新当前目标；动作只有 edit、pause、resume、complete、blocked",
        input_schema = { type = "object", additionalProperties = false,
            required = host.array({ "goal_id", "revision", "action" }),
            properties = {
                goal_id = identifier, revision = rounds,
                action = { type = "string", enum = host.array({ "edit", "pause", "resume", "complete", "blocked" }) },
                objective = text, max_goal_rounds = rounds, blocked_reason = text,
            } },
        executor = { kind = "lua" },
    }, function(turn, call)
        local args = call.arguments or {}
        if not actions[args.action] then fail("GOAL_TOOL_INVALID_UPDATE") end
        local ref = ref_of(args)
        if args.action == "edit" then
            require_human(turn)
            local request = {}
            if type(args.objective) == "string" and args.objective ~= "" then request.objective = args.objective end
            if args.max_goal_rounds ~= nil and not rawequal(args.max_goal_rounds, host.null) then
                if not is_positive_integer(args.max_goal_rounds) then fail("GOAL_INVALID_MAX_ROUNDS") end
                request.max_goal_rounds = args.max_goal_rounds
            end
            if request.objective == nil and request.max_goal_rounds == nil then fail("GOAL_INVALID_EDIT") end
            return succeeded(ctx.goal:edit(turn, ref, request))
        end
        if args.action == "pause" then
            require_human(turn)
            return succeeded(ctx.goal:pause(turn, ref))
        end
        if args.action == "resume" then
            require_human(turn)
            return succeeded(ctx.goal:resume(turn, ref))
        end
        local goal = ctx.goal:get(turn.session_id)
        local kind = authority(turn, goal)
        if args.action == "complete" then return succeeded(ctx.goal:complete(turn, ref)) end
        if type(args.blocked_reason) ~= "string" or args.blocked_reason:match("%S") == nil then
            fail("GOAL_TOOL_INVALID_UPDATE")
        end
        if weak_reasons[normalized_reason(args.blocked_reason)] then fail("GOAL_TOOL_WEAK_BLOCK") end
        if kind == "round" and goal.rounds_started < threshold then fail("GOAL_TOOL_BLOCK_THRESHOLD") end
        return succeeded(ctx.goal:block(turn, ref, { code = "model-reported", message = args.blocked_reason }))
    end)
end }
