local Values = require("cordis.values")
local environment
local host = { null = Values.null, array = Values.array }
function host.await(operation, payload) return environment:await(operation, payload or {}) end
package.preload["bridge.host"] = function() return host end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "错误码不符：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function boot(options)
    options = options or {}
    local logs = { root = { events = {} }, other = { events = {} }, child = { events = {} } }
    local agents = {
        root = { session_id = "root", root_session_id = "root", depth = 0, state = "idle", origin = "user" },
        other = { session_id = "other", root_session_id = "other", depth = 0, state = "idle", origin = "user" },
        child = { session_id = "child", root_session_id = "root", depth = 1, state = "idle", origin = "subagent",
            parent_session_id = "root" },
    }
    local state = { serial = 0, clock = 0, logs = logs, enqueued = {}, settled = {}, admitted = 0, spawned = 0,
        settlement_checks = 0 }
    local context = { agent = {}, session = {}, tools = { entries = {} } }
    function context:provide(name, service) self[name] = service end
    function context.agent:get(id) return agents[id] end
    function context.agent:roots() return host.array({ "other", "root" }) end
    function context.agent:list(session_id)
        local result = host.array()
        for _, agent in pairs(agents) do
            if agent.root_session_id == agents[session_id].root_session_id then result[#result + 1] = agent end
        end
        table.sort(result, function(left, right) return left.session_id < right.session_id end)
        return { agents = result }
    end
    function context.agent:enqueue(session_id, message)
        assert(agents[session_id], "排队目标不是已有会话")
        state.enqueued[#state.enqueued + 1] = { session_id = session_id, message = Values.copy(message, 16) }
    end
    function context.agent:admit() state.admitted = state.admitted + 1 end
    function context.session.event(turn, kind, fields)
        local log = assert(logs[turn.session_id], "会话不存在")
        local event = Values.copy(fields, 32)
        event.kind, event.session_id, event.turn_id, event.seq = kind, turn.session_id, turn.turn_id, #log.events + 1
        log.events[#log.events + 1] = event
        return Values.copy(event, 32)
    end
    function context.session.history(session_id)
        local log = logs[session_id]
        if not log then error({ code = "session_not_found" }, 0) end
        return { events = Values.copy(log.events, 32) }
    end
    function context.tools:register(_, definition, handler)
        self.entries[definition.name] = { definition = definition, handler = handler }
    end
    if options.subagent then
        context.subagent = {}
        function context.subagent:is_settled(session_id)
            state.settlement_checks = state.settlement_checks + 1
            return state.settled[session_id] ~= false
        end
        function context.subagent:start() state.spawned = state.spawned + 1 end
    end
    function state:await(operation)
        if operation == "turn.resource_id" then
            self.serial = self.serial + 1
            return string.format("%032x", self.serial)
        end
        if operation == "turn.clock" then self.clock = self.clock + 1; return { time = "现在", monotonic_ns = self.clock } end
        error("未处理宿主操作：" .. operation)
    end
    environment = state
    require("plugins.goal").setup(context, options.goal_config)
    if options.tools ~= false then require("plugins.tool_goal").setup(context, options.tool_config) end
    if options.driver then require("plugins.goal_round_driver").setup(context) end
    return context, state, agents
end

local function human(session_id)
    session_id = session_id or "root"
    return { session_id = session_id, root_session_id = session_id == "child" and "root" or session_id,
        turn_id = "turn-" .. session_id, depth = session_id == "child" and 1 or 0,
        origin = session_id == "child" and "subagent" or "user", input_source = "user", state = "running" }
end

local function model_turn()
    local turn = human("root")
    turn.input_source = "model"
    return turn
end

local function goal_turn(goal)
    return { session_id = "root", root_session_id = "root", turn_id = "turn-goal", depth = 0, origin = "user",
        input_source = "goal", state = "running",
        goal_round = { id = goal.id, revision = goal.revision, round = goal.rounds_started } }
end

local function tool_call(ctx, turn, name, arguments)
    local entry = assert(ctx.tools.entries[name], "缺少工具 " .. name)
    return entry.handler(turn, { id = "call-" .. name, name = name, arguments = arguments or {} })
end

local function succeeded(result)
    assert(type(result) == "table" and result.state == "succeeded", "工具未成功")
    return result.value
end

local function create_goal(ctx, turn, objective, max_goal_rounds)
    local arguments = { objective = objective }
    if max_goal_rounds ~= nil then arguments.max_goal_rounds = max_goal_rounds end
    return succeeded(tool_call(ctx, turn, "create_goal", arguments)).goal
end

local function update_goal(ctx, turn, goal, action, extra)
    local arguments = { goal_id = goal.id, revision = goal.revision, action = action }
    if extra then for key, value in pairs(extra) do arguments[key] = value end end
    return tool_call(ctx, turn, "update_goal", arguments)
end

local function current(ctx, session_id)
    return ctx.goal:get(session_id or "root")
end

local function count_events(state, session_id)
    return #state.logs[session_id or "root"].events
end

local function queued_for(state, session_id)
    local count = 0
    for _, item in ipairs(state.enqueued) do
        if item.session_id == session_id then count = count + 1 end
    end
    return count
end

local function admit_one(ctx, state, agents, session_id)
    session_id = session_id or "root"
    agents[session_id].state = "idle"
    local before = queued_for(state, session_id)
    ctx.goal_round_driver:on_idle(session_id)
    assert(queued_for(state, session_id) == before + 1, "未向原会话排入目标轮")
    local message
    for index = #state.enqueued, 1, -1 do
        if state.enqueued[index].session_id == session_id then message = state.enqueued[index].message; break end
    end
    assert(ctx.goal_round_driver:on_enter_step(session_id, message), "目标轮未进入步骤")
    return message
end

local function agent_names(agents)
    local names = {}
    for name in pairs(agents) do names[#names + 1] = name end
    table.sort(names)
    return table.concat(names, ",")
end

local function has_activation(value, depth)
    if depth > 12 or type(value) ~= "table" then
        if type(value) ~= "string" then return false end
        return value == "armed" or value == "disarmed" or value:find("activation", 1, true) ~= nil
    end
    for key, item in pairs(value) do
        if key == "activation" or has_activation(key, depth + 1) or has_activation(item, depth + 1) then return true end
    end
    return false
end

function test_ac_gl_001()
    local ctx, state = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "原目标")
    local function rejected()
        local before = current(ctx)
        local events = count_events(state)
        expect_error("GOAL_ALREADY_EXISTS", function() create_goal(ctx, turn, "另一个目标") end)
        local after = current(ctx)
        assert(after.id == before.id and after.revision == before.revision and after.objective == "原目标")
        assert(after.phase == before.phase and count_events(state) == events)
    end
    assert(goal.phase == "active")
    rejected()
    goal = succeeded(update_goal(ctx, turn, current(ctx), "pause")).goal
    assert(goal.phase == "paused")
    rejected()
    goal = succeeded(update_goal(ctx, turn, current(ctx), "resume")).goal
    goal = succeeded(update_goal(ctx, turn, goal, "blocked", { blocked_reason = "缺少发布凭证" })).goal
    assert(goal.phase == "blocked")
    rejected()
end

function test_ac_gl_002()
    local ctx = boot()
    local turn = human()
    local first = create_goal(ctx, turn, "已完成目标")
    first = succeeded(update_goal(ctx, turn, first, "complete")).goal
    assert(first.phase == "complete")
    local second = create_goal(ctx, turn, "下一目标")
    assert(second.id ~= first.id and second.revision == 1 and second.phase == "active")
    assert(current(ctx).id == second.id and current(ctx).objective == "下一目标")
end

function test_ac_gl_003()
    local ctx, state = boot()
    local goal = create_goal(ctx, human(), "省略上限")
    assert(goal.max_goal_rounds == 256 and current(ctx).max_goal_rounds == 256)
    assert(state.logs.root.events[1].goal.max_goal_rounds == 256)
end

function test_ac_gl_004()
    local ctx, state = boot()
    local turn = human()
    for _, max_goal_rounds in ipairs({ 0, -1, 1.5, "256", true }) do
        expect_error("GOAL_INVALID_MAX_ROUNDS", function() create_goal(ctx, turn, "无效上限", max_goal_rounds) end)
    end
    assert(current(ctx) == nil and count_events(state) == 0)
end

function test_ac_gl_005()
    local ctx = boot()
    local created = create_goal(ctx, human(), "读取目标")
    local value = succeeded(tool_call(ctx, human(), "get_goal"))
    assert(value.goal.objective == "读取目标" and value.goal.phase == "active")
    assert(value.goal.id == created.id and value.goal.revision == created.revision)
    value.goal.objective = "篡改副本"
    local again = succeeded(tool_call(ctx, human(), "get_goal"))
    assert(again.goal.objective == "读取目标" and again.goal.revision == created.revision)
end

function test_ac_gl_006()
    local ctx = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "初始目标")
    goal = succeeded(update_goal(ctx, turn, goal, "edit", { objective = "只改内容" })).goal
    assert(goal.phase == "active" and goal.objective == "只改内容" and goal.max_goal_rounds == 256)
    goal = succeeded(update_goal(ctx, turn, goal, "edit", { max_goal_rounds = 4 })).goal
    assert(goal.phase == "active" and goal.objective == "只改内容" and goal.max_goal_rounds == 4)
end

function test_ac_gl_007()
    local ctx, state = boot({ driver = true })
    local turn = human()
    local goal = create_goal(ctx, turn, "暂停后续跑")
    goal = succeeded(update_goal(ctx, turn, goal, "pause")).goal
    assert(goal ~= nil and goal.phase == "paused" and current(ctx).objective == "暂停后续跑")
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 0 and state.admitted == 0 and state.spawned == 0)
end

function test_ac_gl_008()
    local ctx = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "停过再继续")
    goal = succeeded(update_goal(ctx, turn, goal, "blocked", { blocked_reason = "缺少发布凭证" })).goal
    assert(goal.phase == "blocked" and goal.blocked_reason.message == "缺少发布凭证")
    local resumed = succeeded(update_goal(ctx, turn, goal, "resume"))
    assert(resumed.goal.phase == "active" and resumed.activation == "armed" and resumed.goal.blocked_reason == nil)
end

function test_ac_gl_009()
    local ctx = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "解除武装后再许可")
    ctx.goal:observe("agent/created", "root")
    goal = current(ctx)
    assert(goal.phase == "active" and goal.activation == "disarmed")
    local resumed = succeeded(update_goal(ctx, turn, goal, "resume"))
    assert(resumed.goal.phase == "active" and resumed.activation == "armed" and resumed.goal.blocked_reason == nil)
end

function test_ac_gl_010()
    local ctx, state, agents = boot({ driver = true })
    local turn = human()
    local goal = create_goal(ctx, turn, "轮次耗尽", 1)
    admit_one(ctx, state, agents)
    goal = current(ctx)
    assert(goal.rounds_started == 1)
    goal = succeeded(update_goal(ctx, turn, goal, "blocked", { blocked_reason = "缺少发布凭证" })).goal
    local events, reason = count_events(state), goal.blocked_reason
    expect_error("GOAL_INVALID_TRANSITION", function() update_goal(ctx, turn, goal, "resume") end)
    local after = current(ctx)
    assert(after.phase == "blocked" and after.revision == goal.revision)
    assert(after.blocked_reason.code == reason.code and after.blocked_reason.message == reason.message)
    assert(count_events(state) == events)
end

function test_ac_gl_011()
    local ctx, state, agents = boot({ driver = true })
    local turn = human()
    local goal = create_goal(ctx, turn, "人来完成")
    local completed = succeeded(update_goal(ctx, turn, goal, "complete"))
    assert(completed.goal.phase == "complete" and completed.activation == "disarmed")
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 0)
    goal = create_goal(ctx, turn, "目标轮来完成", 4)
    admit_one(ctx, state, agents)
    goal = current(ctx)
    goal = succeeded(update_goal(ctx, goal_turn(goal), goal, "complete")).goal
    local queued = #state.enqueued
    ctx.goal_round_driver:on_idle("root")
    assert(goal.phase == "complete" and #state.enqueued == queued and state.spawned == 0)
end

function test_ac_gl_012()
    local ctx, state, agents = boot({ driver = true })
    local turn = human()
    local goal = create_goal(ctx, turn, "阻塞门槛")
    local function rejected(code, callback)
        local revision, events = current(ctx).revision, count_events(state)
        expect_error(code, callback)
        assert(current(ctx).revision == revision and count_events(state) == events)
    end
    rejected("GOAL_TOOL_INVALID_UPDATE", function()
        update_goal(ctx, turn, current(ctx), "blocked", { blocked_reason = "   " })
    end)
    for _, reason in ipairs({ "难度", "不确定", "还有活可干", "difficulty", "uncertainty", "useful remaining work" }) do
        rejected("GOAL_TOOL_WEAK_BLOCK", function()
            update_goal(ctx, turn, current(ctx), "blocked", { blocked_reason = reason })
        end)
    end
    admit_one(ctx, state, agents)
    admit_one(ctx, state, agents)
    assert(current(ctx).rounds_started == 2)
    rejected("GOAL_TOOL_BLOCK_THRESHOLD", function()
        update_goal(ctx, goal_turn(current(ctx)), current(ctx), "blocked", { blocked_reason = "缺少发布凭证" })
    end)
    admit_one(ctx, state, agents)
    local accepted = succeeded(update_goal(ctx, goal_turn(current(ctx)), current(ctx), "blocked",
        { blocked_reason = "缺少发布凭证" })).goal
    assert(accepted.phase == "blocked" and accepted.rounds_started == 3)
    local isolated = { tools = { entries = {}, register = function() error("无效下限不应注册") end } }
    for _, value in ipairs({ 0, -1, 1.5, "3" }) do
        expect_error("GOAL_INVALID_BLOCK_THRESHOLD", function()
            require("plugins.tool_goal").setup(isolated, { blocked_after_consecutive_rounds = value })
        end)
    end
end

function test_ac_gl_013()
    local ctx, state = boot({ driver = true })
    local turn = human()
    local goal = create_goal(ctx, turn, "人可以直接阻塞")
    assert(goal.rounds_started == 0)
    local blocked = succeeded(update_goal(ctx, turn, goal, "blocked", { blocked_reason = "  缺少发布凭证  " }))
    assert(blocked.goal.phase == "blocked" and blocked.activation == "disarmed")
    assert(blocked.goal.blocked_reason.code == "model-reported" and blocked.goal.blocked_reason.message == "缺少发布凭证")
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 0)
end

function test_ac_gl_014()
    local ctx, state = boot()
    local goal = create_goal(ctx, human(), "权限不足不能收尾")
    local function unchanged(callback)
        local before, events = current(ctx), count_events(state)
        callback()
        local after = current(ctx)
        assert(after.id == before.id and after.revision == before.revision and after.phase == "active")
        assert(count_events(state) == events)
    end
    local mismatched = goal_turn(goal)
    mismatched.goal_round.revision = goal.revision + 1
    for _, turn in ipairs({ model_turn(), human("child"), mismatched }) do
        unchanged(function()
            expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function() update_goal(ctx, turn, goal, "complete") end)
            expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function()
                update_goal(ctx, turn, goal, "blocked", { blocked_reason = "缺少发布凭证" })
            end)
        end)
    end
end

function test_ac_gl_015()
    local ctx, state = boot()
    local parent = create_goal(ctx, human(), "父会话目标")
    expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function() create_goal(ctx, human("child"), "子会话目标") end)
    local after = current(ctx)
    assert(after.id == parent.id and after.revision == parent.revision and after.objective == "父会话目标")
    assert(current(ctx, "child") == nil and count_events(state, "child") == 0 and count_events(state) == 1)
end

function test_ac_gl_016()
    local ctx, state = boot()
    local parent = create_goal(ctx, human(), "父会话目标")
    local child = human("child")
    for _, action in ipairs({ "edit", "pause", "resume" }) do
        local extra = action == "edit" and { objective = "子代理改写" } or nil
        expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function() update_goal(ctx, child, parent, action, extra) end)
    end
    local after = current(ctx)
    assert(after.id == parent.id and after.revision == parent.revision and after.phase == "active")
    assert(after.objective == "父会话目标" and count_events(state) == 1)
end

function test_ac_gl_017()
    local ctx, state = boot()
    local turn = model_turn()
    expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function() create_goal(ctx, turn, "模型自建") end)
    assert(current(ctx) == nil and count_events(state) == 0)
    local goal = create_goal(ctx, human(), "只接受人")
    for _, action in ipairs({ "edit", "pause", "resume" }) do
        local extra = action == "edit" and { objective = "模型改写" } or nil
        expect_error("GOAL_TOOL_AUTHORITY_REQUIRED", function() update_goal(ctx, turn, goal, action, extra) end)
    end
    local after = current(ctx)
    assert(after.id == goal.id and after.revision == goal.revision and after.phase == "active")
    assert(after.objective == "只接受人" and count_events(state) == 1)
end

function test_ac_gl_018()
    local ctx, state = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "将被清空")
    local tombstone = ctx.goal:clear(turn, { id = goal.id, revision = goal.revision })
    assert(current(ctx) == nil and tombstone.revision == goal.revision + 1)
    local read = succeeded(tool_call(ctx, turn, "get_goal"))
    assert(rawequal(read.goal, host.null))
    local events = state.logs.root.events
    assert(#events == 2 and events[1].operation == "create" and events[1].goal.id == goal.id)
    assert(events[2].kind == "goal/change" and events[2].operation == "clear")
    assert(events[2].cleared.id == goal.id and events[2].cleared.revision == goal.revision + 1)
end

function test_ac_gl_019()
    local ctx, state = boot()
    local goal = create_goal(ctx, human(), "不能用工具清空")
    local names = {}
    for name in pairs(ctx.tools.entries) do names[#names + 1] = name end
    table.sort(names)
    assert(table.concat(names, ",") == "create_goal,get_goal,update_goal")
    local enum = ctx.tools.entries.update_goal.definition.input_schema.properties.action.enum
    assert(#enum == 5)
    for _, action in ipairs(enum) do assert(action ~= "clear") end
    local events = count_events(state)
    expect_error("GOAL_TOOL_INVALID_UPDATE", function()
        update_goal(ctx, human(), goal, "clear")
    end)
    assert(current(ctx).id == goal.id and current(ctx).revision == goal.revision and count_events(state) == events)
end

function test_ac_gl_020()
    local ctx, state = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "全程快照", 9)
    goal = succeeded(update_goal(ctx, turn, goal, "edit", { objective = "改写后的目标" })).goal
    goal = succeeded(update_goal(ctx, turn, goal, "pause")).goal
    goal = succeeded(update_goal(ctx, turn, goal, "resume")).goal
    succeeded(update_goal(ctx, turn, goal, "complete"))
    goal = create_goal(ctx, turn, "另一目标")
    succeeded(update_goal(ctx, turn, goal, "blocked", { blocked_reason = "缺少发布凭证" }))
    local expected = {
        { operation = "create", phase = "active", objective = "全程快照", max_goal_rounds = 9, revision = 1 },
        { operation = "edit", phase = "active", objective = "改写后的目标", max_goal_rounds = 9, revision = 2 },
        { operation = "pause", phase = "paused", objective = "改写后的目标", max_goal_rounds = 9, revision = 3 },
        { operation = "resume", phase = "active", objective = "改写后的目标", max_goal_rounds = 9, revision = 4 },
        { operation = "complete", phase = "complete", objective = "改写后的目标", max_goal_rounds = 9, revision = 5 },
        { operation = "create", phase = "active", objective = "另一目标", max_goal_rounds = 256, revision = 1 },
        { operation = "blocked", phase = "blocked", objective = "另一目标", max_goal_rounds = 256, revision = 2 },
    }
    assert(#state.logs.root.events == #expected)
    for index, event in ipairs(state.logs.root.events) do
        local want = expected[index]
        assert(event.kind == "goal/change" and event.version == 1 and event.operation == want.operation)
        assert(event.rounds_started == 0 and event.created_at ~= nil and event.updated_at >= event.created_at)
        assert(event.goal.id ~= nil and event.goal.revision == want.revision)
        assert(event.goal.phase == want.phase and event.goal.objective == want.objective)
        assert(event.goal.max_goal_rounds == want.max_goal_rounds)
        assert(event.activation == nil and event.goal.activation == nil)
        if want.phase == "blocked" then
            assert(event.goal.blocked_reason.code == "model-reported" and event.goal.blocked_reason.message == "缺少发布凭证")
        else
            assert(event.goal.blocked_reason == nil)
        end
    end
end

function test_ac_gl_021()
    local ctx, state = boot()
    local turn = human()
    local goal = create_goal(ctx, turn, "修订校验")
    local events = count_events(state)
    expect_error("GOAL_STALE_REVISION", function()
        update_goal(ctx, turn, { id = goal.id, revision = goal.revision + 1 }, "edit", { objective = "过期修订" })
    end)
    expect_error("GOAL_STALE_REVISION", function()
        update_goal(ctx, turn, { id = "goal-stale", revision = goal.revision }, "pause")
    end)
    expect_error("GOAL_STALE_REVISION", function()
        ctx.goal:clear(turn, { id = goal.id, revision = goal.revision + 3 })
    end)
    local after = current(ctx)
    assert(after.id == goal.id and after.revision == goal.revision and count_events(state) == events)
end

function test_ac_gl_022()
    local ctx, state = boot()
    local turn = human()
    create_goal(ctx, turn, "恢复后仍在")
    local function disarmed_active()
        local goal = current(ctx)
        assert(goal.phase == "active" and goal.activation == "disarmed" and goal.objective == "恢复后仍在")
    end
    ctx.goal:observe("agent/created", "root")
    disarmed_active()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    ctx.goal:observe("restore", "root")
    disarmed_active()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    ctx.goal:observe("fork", "root")
    disarmed_active()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    require("plugins.goal").setup(ctx)
    disarmed_active()
    for _, event in ipairs(state.logs.root.events) do assert(not has_activation(event, 0)) end
end

function test_ac_gl_023()
    local ctx, state = boot({ driver = true })
    local turn = human()
    create_goal(ctx, turn, "没有许可不开轮")
    local function quiet()
        local queued = #state.enqueued
        ctx.goal_round_driver:on_idle("root")
        assert(#state.enqueued == queued and current(ctx).phase == "active" and current(ctx).activation == "disarmed")
        assert(state.admitted == 0 and state.spawned == 0)
    end
    ctx.goal:observe("agent/created", "root")
    quiet()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    ctx.goal:observe("restore", "root")
    quiet()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    ctx.goal:observe("fork", "root")
    quiet()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    require("plugins.goal").setup(ctx)
    require("plugins.goal_round_driver").setup(ctx)
    quiet()
    succeeded(update_goal(ctx, turn, current(ctx), "resume"))
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 1 and state.enqueued[1].session_id == "root")
    assert(state.enqueued[1].message.source.kind == "goal" and state.admitted == 0 and state.spawned == 0)
end

function test_ac_gl_024()
    local ctx, state = boot({ driver = false })
    create_goal(ctx, human(), "只挂服务")
    assert(current(ctx).phase == "active" and #state.enqueued == 0 and state.admitted == 0 and state.spawned == 0)
    require("plugins.goal").setup(ctx)
    assert(current(ctx).phase == "active" and current(ctx).activation == "disarmed")
    assert(#state.enqueued == 0 and state.admitted == 0)
    local again, again_state, agents = boot({ driver = false })
    create_goal(again, human(), "后挂驱动器")
    assert(current(again).activation == "armed")
    require("plugins.goal_round_driver").setup(again)
    assert(current(again).phase == "active" and current(again).activation == "armed")
    agents.root.state = "idle"
    again.goal_round_driver:on_idle("root")
    assert(#again_state.enqueued == 1 and again_state.enqueued[1].session_id == "root")
    assert(again_state.enqueued[1].message.source.kind == "goal")
    assert(again_state.admitted == 0 and again_state.spawned == 0)
end

function test_ac_gl_025()
    local ctx, state, agents = boot({ driver = true, subagent = true })
    local names = agent_names(agents)
    create_goal(ctx, human(), "同会话续跑")
    agents.root.state = "running"
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 0)
    agents.root.state = "idle"
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 1 and state.enqueued[1].session_id == "root")
    local message = state.enqueued[1].message
    assert(message.source.kind == "goal" and message.source.round == 1 and message.text:find("同会话续跑", 1, true))
    assert(current(ctx).rounds_started == 0 and current(ctx).phase == "active")
    assert(state.settlement_checks >= 1 and state.admitted == 0 and state.spawned == 0)
    assert(agent_names(agents) == names)
end

function test_ac_gl_026()
    local ctx, state, agents = boot({ driver = true, subagent = true })
    create_goal(ctx, human(), "等后代停稳")
    state.settled.root = false
    agents.root.state = "idle"
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 0 and state.settlement_checks >= 1 and state.spawned == 0 and state.admitted == 0)
    state.settled.root = true
    ctx.goal_round_driver:on_idle("root")
    assert(#state.enqueued == 1 and state.enqueued[1].session_id == "root" and state.spawned == 0)
end

function test_ac_gl_027()
    local ctx, state, agents = boot({ driver = true })
    create_goal(ctx, human(), "只计进入步骤的轮")
    assert(ctx.goal_round_driver:on_enter_step("root", { source = { kind = "user" }, text = "人的插话" }) == false)
    ctx.session.event(human(), "input", { text = "人的插话", source = { kind = "user" } })
    assert(current(ctx).rounds_started == 0)
    agents.root.state = "idle"
    ctx.goal_round_driver:on_idle("root")
    local rejected = state.enqueued[1].message
    ctx.goal_round_driver:reject_reservation("root")
    assert(ctx.goal_round_driver:on_enter_step("root", rejected) == false)
    assert(current(ctx).rounds_started == 0)
    local rounds = 0
    for _, event in ipairs(state.logs.root.events) do
        if event.kind == "goal/round" then rounds = rounds + 1 end
    end
    assert(rounds == 0)
    admit_one(ctx, state, agents)
    assert(current(ctx).rounds_started == 1)
    rounds = 0
    for _, event in ipairs(state.logs.root.events) do
        if event.kind == "goal/round" then rounds = rounds + 1 end
    end
    assert(rounds == 1)
end

function test_ac_gl_028()
    local ctx, state, agents = boot({ driver = true })
    create_goal(ctx, human(), "上限用尽", 2)
    admit_one(ctx, state, agents)
    admit_one(ctx, state, agents)
    assert(current(ctx).rounds_started == 2 and #state.enqueued == 2)
    local events = count_events(state)
    ctx.goal_round_driver:on_idle("root")
    local goal = current(ctx)
    assert(goal.phase == "blocked" and goal.activation == "disarmed")
    assert(goal.blocked_reason.code == "round-limit" and goal.blocked_reason.message ~= "")
    assert(#state.enqueued == 2 and count_events(state) == events + 1)
    ctx.goal_round_driver:on_idle("root")
    assert(current(ctx).phase == "blocked" and #state.enqueued == 2 and state.spawned == 0)
end

function test_ac_gl_029()
    local ctx, state, agents = boot({ driver = true })
    local turn = human()
    create_goal(ctx, turn, "取消进行中的轮")
    local message = admit_one(ctx, state, agents)
    ctx.goal_round_driver:on_cancel("root", { message_id = message.source.message_id })
    assert(current(ctx).phase == "active")
    ctx.goal_round_driver:on_idle("root")
    assert(current(ctx).phase == "paused" and current(ctx).activation == "disarmed")
    assert(queued_for(state, "root") == 1)
    ctx.goal_round_driver:on_idle("root")
    assert(current(ctx).phase == "paused" and queued_for(state, "root") == 1)
    create_goal(ctx, human("other"), "无关取消")
    agents.other.state = "idle"
    ctx.goal_round_driver:on_idle("other")
    assert(queued_for(state, "other") == 1 and current(ctx, "other").activation == "armed")
    ctx.goal_round_driver:on_cancel("other", { message_id = "not-this-round" })
    assert(current(ctx, "other").phase == "active" and current(ctx, "other").activation == "disarmed")
    ctx.goal_round_driver:on_idle("other")
    assert(current(ctx, "other").phase == "active" and queued_for(state, "other") == 1 and state.spawned == 0)
end

function test_ac_gl_030()
    local ctx, state = boot({ driver = true })
    local driver = ctx.goal_round_driver
    local goal = create_goal(ctx, human(), "卸下后仍有效")
    local events = count_events(state)
    driver:unload()
    assert(current(ctx).phase == "active" and current(ctx).activation == "disarmed" and count_events(state) == events)
    driver:on_idle("root")
    assert(#state.enqueued == 0)
    local resumed = succeeded(update_goal(ctx, human(), current(ctx), "resume"))
    events = count_events(state)
    assert(resumed.activation == "armed" and resumed.goal.phase == "active")
    driver:on_process_close()
    assert(current(ctx).phase == "active" and current(ctx).activation == "disarmed" and count_events(state) == events)
    succeeded(update_goal(ctx, human(), current(ctx), "resume"))
    events = count_events(state)
    ctx.goal:unload()
    assert(current(ctx).phase == "active" and current(ctx).activation == "disarmed" and count_events(state) == events)
    assert(current(ctx).objective == "卸下后仍有效")
end

function test_ac_gl_031()
    local ctx, state = boot()
    function ctx.session.raw_events(session_id)
        local log = state.logs[session_id]
        return log and log.events or {}
    end
    require("plugins.agent_team").setup(ctx)
    local turn = human("root")
    local goal = create_goal(ctx, turn, "做完印章")
    local log = state.logs.root.events
    local task = { id = "task-1", revision = 1, status = "pending", subject = "剩一项", description = "还没做" }
    log[#log + 1] = { kind = "team/mode", version = 2, enabled = true }
    log[#log + 1] = { kind = "team/task", version = 2, task = task }
    local before = #log
    expect_error("GOAL_TEAM_UNFINISHED", function() update_goal(ctx, turn, goal, "complete") end)
    assert(current(ctx).phase == "active" and current(ctx).revision == goal.revision)
    assert(task.status == "pending" and #log == before)
    log[#log + 1] = { kind = "team/task", version = 2, task = {
        id = "task-1", revision = 2, status = "completed", subject = "剩一项", description = "还没做",
    } }
    local done = succeeded(update_goal(ctx, turn, goal, "complete")).goal
    assert(done.phase == "complete" and task.status == "pending")
end

local function run_named(name)
    local case = _G[name]
    assert(type(case) == "function", "未知目标测试：" .. tostring(name))
    case()
end

if arg and arg[1] then
    run_named(arg[1])
else
    for index = 1, 31 do
        local name = string.format("test_ac_gl_%03d", index)
        local ok, err = xpcall(run_named, function(issue)
            if type(issue) == "table" then return tostring(issue.code) .. "\n" .. debug.traceback("", 2) end
            return debug.traceback(tostring(issue), 2)
        end, name)
        if not ok then error(name .. " 未通过\n" .. tostring(err), 0) end
    end
end
print("目标单测通过")
