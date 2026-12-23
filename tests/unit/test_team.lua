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

local function items(...)
    return Values.array({ ... })
end

local function fixture(max_tasks, default_enabled, force_disabled)
    local agents = {
        root = { session_id = "root", root_session_id = "root", depth = 0, state = "idle", name = "lead" },
        coder = { session_id = "coder", root_session_id = "root", parent_session_id = "root", depth = 1, state = "idle", name = "coder" },
        reviewer = { session_id = "reviewer", root_session_id = "root", parent_session_id = "root", depth = 1, state = "idle", name = "reviewer" },
        unnamed = { session_id = "unnamed", root_session_id = "root", parent_session_id = "root", depth = 1, state = "idle" },
        oneshot = { session_id = "oneshot", root_session_id = "root", parent_session_id = "root", depth = 1, state = "idle", name = "oneshot" },
        grand = { session_id = "grand", root_session_id = "root", parent_session_id = "coder", depth = 2, state = "idle", name = "grand" },
        other = { session_id = "other", root_session_id = "other", depth = 0, state = "idle", name = "lead" },
    }
    local descriptors = {
        coder = { name = "coder", mode = "continuable", provider = "spawn" },
        reviewer = { name = "reviewer", mode = "continuable", provider = "spawn" },
        unnamed = { mode = "continuable", provider = "spawn" },
        oneshot = { name = "oneshot", mode = "one-shot", provider = "spawn" },
        grand = { name = "grand", mode = "continuable", provider = "spawn" },
    }
    local state = {
        events = {}, tools = {}, calls = { schedule = 0, enqueue = 0, queue = 0, send = 0, start = 0, stop = 0, kill = 0 },
        inbox = {}, jobs = { { job_id = "job-7", status = "running" } },
        receipt = { state = "succeeded", value = { kind = "activation", name = "coder" } },
    }
    local context = { session = {}, agent = {}, tools = {}, subagent = {}, jobs = {} }
    function context:provide(name, service) self[name] = service end
    function context.agent:get(id) return agents[id] end
    function context.agent:require_agent(id) return agents[id] or error({ code = "agent_not_found" }, 0) end
    function context.agent:tree() return { state = state.tree_state or "open", agents = agents } end
    function context.agent:schedule() state.calls.schedule = state.calls.schedule + 1; return false end
    function context.agent:enqueue() state.calls.enqueue = state.calls.enqueue + 1 end
    function context.agent:queue(id, notification)
        state.calls.queue = state.calls.queue + 1
        state.inbox[id] = state.inbox[id] or {}
        state.inbox[id][#state.inbox[id] + 1] = notification
    end
    function context.agent:list()
        local result = host.array()
        for id, agent in pairs(agents) do
            local descriptor = descriptors[id]
            result[#result + 1] = {
                session_id = id, state = agent.state, depth = agent.depth,
                name = descriptor and descriptor.name or (agent.depth == 0 and "lead" or id),
            }
        end
        table.sort(result, function(left, right) return left.session_id < right.session_id end)
        return { agents = result }
    end
    function context.session.event(turn, kind, fields)
        if state.fault == "before_store" then state.fault = nil; error({ code = "storage_error" }, 0) end
        local stored = Values.copy(fields, 16)
        stored.kind, stored.session_id, stored.turn_id = kind, turn.session_id, turn.turn_id
        state.events[#state.events + 1] = stored
        if state.fault == "after_store" then
            local code = state.fault_code or "storage_error"
            state.fault = nil
            error({ code = code }, 0)
        end
        return stored
    end
    function context.session.raw_events(session_id)
        local page = host.array()
        for _, event in ipairs(state.events) do
            if event.session_id == session_id then page[#page + 1] = event end
        end
        return page
    end
    function context.session.header(id)
        local agent = agents[id]
        if agent == nil then return nil end
        return { session_id = id, root_session_id = agent.root_session_id, depth = agent.depth,
            parent_session_id = agent.parent_session_id }
    end
    function context.session.descriptor(id) return descriptors[id] end
    function context.session.catalog(parent_id)
        local result = host.array()
        for id, descriptor in pairs(descriptors) do
            local agent = agents[id]
            if agent and agent.parent_session_id == parent_id then
                result[#result + 1] = { child_session_id = id, name = descriptor.name, mode = descriptor.mode,
                    provider = descriptor.provider }
            end
        end
        return result
    end
    function context.tools:register(_, descriptor, handler)
        local entry = { descriptor = descriptor, handler = handler }
        state.tools[descriptor.name] = entry
        return function()
            if state.tools[descriptor.name] == entry then state.tools[descriptor.name] = nil end
        end
    end
    function context.subagent.start()
        state.calls.start = state.calls.start + 1
        return state.receipt
    end
    function context.subagent.send_message()
        state.calls.send = state.calls.send + 1
        return { messageId = "m-1" }
    end
    function context.subagent.stop(id)
        state.calls.stop = state.calls.stop + 1
        if agents[id] then agents[id].state = "idle" end
        return true
    end
    function context.jobs:list() state.calls.kill = state.calls.kill; return state.jobs end
    function context.jobs:kill() state.calls.kill = state.calls.kill + 1 end
    function state:await(operation)
        if operation == "turn.clock" then
            if self.hold_clock and self.hold_clock > 0 then
                self.hold_clock = self.hold_clock - 1
                coroutine.yield("clock")
            end
            return { time = "现在", monotonic_ns = 1 }
        end
        if operation == "turn.frame" then return end
        if operation == "turn.storage_flush" then
            if self.flush_error then error({ code = self.flush_error }, 0) end
            return self.flush_result
        end
        error("未处理宿主操作：" .. operation)
    end
    environment = state
    require("plugins.agent_team").setup(context, {
        maxTasks = max_tasks, defaultEnabled = default_enabled, forceDisabled = force_disabled,
    })
    require("plugins.tool_agent_team").setup(context)
    local turns = {}
    for id, agent in pairs(agents) do
        turns[id] = { session_id = id, root_session_id = agent.root_session_id, turn_id = id .. "-turn",
            depth = agent.depth, state = "running" }
    end
    return { team = context.agent_team, tools = context.tool_agent_team, state = state, turns = turns,
        agents = agents, descriptors = descriptors, agent = context.agent, subagent = context.subagent, jobs = state.jobs }
end

local function execute(fx, turn, name, arguments)
    local entry = fx.state.tools[name]
    assert(entry, "工具未露出：" .. tostring(name))
    return entry.handler(turn, { id = "call", arguments = arguments or {} })
end

local function unwrap(result)
    assert(type(result) == "table" and result.state == "succeeded", "工具没有成功返回")
    return result.value
end

local function boot(max_tasks)
    local fx = fixture(max_tasks)
    fx.team:set_enabled(fx.turns.root, true)
    fx.tools:prepare(fx.turns.root)
    return fx
end

local function create(fx, turn, subject, extra)
    extra = extra or {}
    local arguments = { subject = subject, description = extra.description or (subject .. "的验收说明") }
    if extra.blocked_by ~= nil then arguments.blocked_by = extra.blocked_by end
    if extra.write_scopes ~= nil then arguments.write_scopes = extra.write_scopes end
    local view = unwrap(execute(fx, turn or fx.turns.root, "team_task_create", arguments))
    assert(view.ownerId == nil and view.ownerName == nil and type(view.ready) == "boolean")
    return view
end

local function update(fx, turn, arguments)
    local view = unwrap(execute(fx, turn, "team_task_update", arguments))
    assert(view.ownerId == nil and type(view.ready) == "boolean")
    return view
end

local function get_task(fx, turn, id)
    return unwrap(execute(fx, turn or fx.turns.root, "team_task_get", { task_id = id }))
end

local function count_kind(fx, kind, session_id)
    local total = 0
    for _, event in ipairs(fx.state.events) do
        if event.kind == kind and (session_id == nil or event.session_id == session_id) then total = total + 1 end
    end
    return total
end

local function latest(fx, id)
    local found
    for _, event in ipairs(fx.state.events) do
        if event.kind == "team/task" and event.task and (id == nil or event.task.id == id) then found = event end
    end
    return found
end

local function assert_snapshot(event, id, revision, status)
    assert(event.session_id == "root" and event.version == 2 and event.teamId == "root" and event.kind == "team/task")
    local task = event.task
    assert(task.id == id and task.revision == revision and task.status == status)
    assert(type(task.subject) == "string" and task.subject ~= "" and type(task.description) == "string")
    assert(type(task.blockedBy) == "table" and type(task.writeScopes) == "table")
    assert(task.ready == nil and task.writeScopeWarnings == nil and task.owner == nil)
    return task
end

local function list_all(fx, arguments)
    local all, cursor = {}, 0
    repeat
        local query = {}
        for key, value in pairs(arguments or {}) do query[key] = value end
        query.cursor, query.limit = cursor, query.limit or 100
        local page = unwrap(execute(fx, fx.turns.root, "team_task_list", query))
        for _, task in ipairs(page.tasks) do all[#all + 1] = task end
        cursor = page.nextCursor
    until cursor == nil
    return all
end

local function test_ac_tm_035()
    local fx = fixture(nil, false)
    assert(fx.team:apply_default(fx.turns.root) == false)
    local exposed = fx.tools:prepare(fx.turns.root)
    assert(#exposed.tools == 0 and exposed.policy == "" and next(fx.state.tools) == nil)
    local child = fx.tools:prepare(fx.turns.coder)
    assert(#child.tools == 0 and child.policy == "")
    assert(fx.team:is_enabled(fx.turns.root) == false and count_kind(fx, "team/mode") == 0)
    fx.state.events[#fx.state.events + 1] = { kind = "team/mode", session_id = "root", version = 2, enabled = true }
    assert(fx.team:apply_default(fx.turns.root) == false)
    assert(fx.team:is_enabled(fx.turns.root) == true)
    local stored_off = fixture()
    stored_off.state.events[1] = { kind = "team/mode", session_id = "root", version = 2, enabled = false }
    assert(stored_off.team:apply_default(stored_off.turns.root) == false)
    assert(stored_off.team:is_enabled(stored_off.turns.root) == false)
    assert(count_kind(stored_off, "team/mode") == 1)
end

local function test_ac_tm_034()
    local fx = fixture()
    assert(fx.team:apply_default(fx.turns.root) == true)
    assert(fx.team:apply_default(fx.turns.root) == false)
    assert(count_kind(fx, "team/mode") == 1)
    assert(#fx.tools:prepare(fx.turns.root).tools == 4)
    local child = fx.tools:prepare(fx.turns.coder)
    assert(#child.tools == 4 and child.policy:find("多成员", 1, true))
end

local function test_ac_tm_039()
    local fresh = fixture(nil, false, true)
    assert(fresh.team:apply_default(fresh.turns.root) == false)
    assert(fresh.team:is_enabled(fresh.turns.root) == false and count_kind(fresh, "team/mode") == 0)
    assert(#fresh.tools:prepare(fresh.turns.root).tools == 0)
    local stored = fixture(nil, false, true)
    stored.state.events[1] = { kind = "team/mode", session_id = "root", version = 2, enabled = true }
    assert(stored.team:apply_default(stored.turns.root) == false)
    assert(stored.team:is_enabled(stored.turns.root) == false)
    assert(count_kind(stored, "team/mode") == 2)
    assert(#stored.tools:prepare(stored.turns.root).tools == 0)
    assert(stored.team:apply_default(stored.turns.root) == false)
    assert(count_kind(stored, "team/mode") == 2)
end

local function test_ac_tm_036()
    local fx = fixture()
    fx.state.events[1] = { kind = "terminal", session_id = "root", state = "succeeded" }
    assert(fx.team:apply_default(fx.turns.root) == true)
    assert(fx.team:apply_default(fx.turns.coder) == false)
    assert(fx.team:apply_default(fx.turns.root) == false)
    assert(count_kind(fx, "team/mode") == 1 and fx.team:is_enabled(fx.turns.root))
end

local function test_ac_tm_002()
    local fx = fixture()
    fx.team:set_enabled(fx.turns.root, true)
    expect_error("permission_denied", function() fx.team:set_enabled(fx.turns.coder, false) end)
    assert(count_kind(fx, "team/mode", "root") == 1 and count_kind(fx, "team/mode", "coder") == 0)
    local child = fx.tools:prepare(fx.turns.coder)
    assert(child.policy == fx.tools:policy() and child.policy ~= "")
    local names = {}
    for _, name in ipairs(child.tools) do names[name] = true end
    assert(names.team_task_create and names.team_task_get and names.team_task_list and names.team_task_update)
    assert(#child.tools == 4)
    local other = fx.tools:prepare(fx.turns.other)
    assert(#other.tools == 0 and other.policy == "")
    local again = fx.tools:prepare(fx.turns.reviewer)
    assert(again.policy == child.policy and #again.tools == 4)
end

local function test_ac_tm_003()
    local fx = boot()
    local before = fx.agent:list().agents
    fx.team:set_enabled(fx.turns.root, false)
    local exposed = fx.tools:prepare(fx.turns.coder)
    assert(#exposed.tools == 0 and exposed.policy == "" and fx.state.tools.team_task_create == nil)
    local after = fx.agent:list().agents
    assert(#before == #after)
    for index, agent in ipairs(before) do assert(agent.session_id == after[index].session_id) end
    assert(fx.state.calls.stop == 0)
    local events = #fx.state.events
    expect_error("permission_denied", function() fx.team:create(fx.turns.root, { subject = "关闭后", description = "不能写" }) end)
    assert(#fx.state.events == events)
end

local function test_ac_tm_004()
    local fx = boot()
    local created = create(fx, fx.turns.coder, "留下的任务")
    fx.team:set_enabled(fx.turns.root, false)
    fx.tools:prepare(fx.turns.root)
    assert(fx.state.tools.team_task_get == nil)
    local page = fx.team:list(fx.turns.root, {})
    assert(#page.tasks == 1 and page.tasks[1].id == created.id and page.tasks[1].subject == "留下的任务")
    local event = latest(fx, created.id)
    assert_snapshot(event, created.id, 1, "pending")
    assert(fx.team:get(fx.turns.coder, { task_id = created.id }).revision == 1)
end

local function test_ac_tm_005()
    local fx = boot()
    fx.state.events[#fx.state.events + 1] = { kind = "team/member", session_id = "root", version = 2, teamId = "root",
        member = { id = "ghost", name = "旧名册", phase = "active" } }
    fx.state.events[#fx.state.events + 1] = { kind = "team/message/queued", session_id = "root", version = 2, teamId = "root",
        message = { id = "mail-1", targetId = "coder", content = "不要投递" } }
    fx.state.inbox.coder = { { text = "原消息" } }
    local members = fx.team:historical_members(fx.turns.root)
    local mailbox = fx.team:historical_mailbox(fx.turns.root)
    assert(#members == 1 and members[1].id == "ghost" and members[1].name == "旧名册" and members[1].phase == "active")
    assert(#mailbox == 1 and mailbox[1].id == "mail-1" and mailbox[1].kind == "team/message/queued")
    assert(fx.state.calls.queue == 0 and #fx.state.inbox.coder == 1 and fx.state.inbox.coder[1].text == "原消息")
    local task = create(fx, fx.turns.root, "不给历史名册")
    local events = #fx.state.events
    expect_error("agent_not_found", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "ghost" })
    end)
    expect_error("agent_not_found", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "旧名册" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == 1)
    assert(fx.state.calls.queue == 0 and #fx.state.inbox.coder == 1)
end

local function test_ac_tm_006()
    local fx = boot()
    expect_error("TEAM_INVALID_ARGUMENT", function() create(fx, fx.turns.coder, string.rep("题", 201)) end)
    assert(count_kind(fx, "team/task") == 0)
    local first = create(fx, fx.turns.coder, string.rep("题", 200))
    assert(first.id == "task-1" and first.revision == 1 and first.status == "pending" and first.owner == nil and first.ready == true)
    local stored = assert_snapshot(latest(fx, "task-1"), "task-1", 1, "pending")
    assert(stored.ownerId == nil and #stored.blockedBy == 0 and utf8.len(stored.subject) == 200)
    assert(count_kind(fx, "team/task", "coder") == 0 and count_kind(fx, "team/task", "root") == 1)
    local second = create(fx, fx.turns.reviewer, "下游", { blocked_by = items("task-1") })
    assert(second.id == "task-2" and second.ready == false)
    assert(assert_snapshot(latest(fx, "task-2"), "task-2", 1, "pending").blockedBy[1] == "task-1")
    assert(#fx.team:list(fx.turns.other, {}).tasks == 0 and count_kind(fx, "team/task", "other") == 0)
    local events = #fx.state.events
    expect_error("permission_denied", function() fx.team:create(fx.turns.other, { subject = "别的树", description = "不能写进根" }) end)
    assert(#fx.state.events == events)
end

local function test_ac_tm_007()
    local fx = boot()
    for index = 1, 256 do create(fx, fx.turns.root, "额度" .. index) end
    local events = #fx.state.events
    expect_error("TEAM_TASK_LIMIT", function() create(fx, fx.turns.root, "超额") end)
    assert(#fx.state.events == events)
    update(fx, fx.turns.root, { task_id = "task-1", expected_revision = 1, action = "delete" })
    local tombstone = assert_snapshot(latest(fx, "task-1"), "task-1", 2, "deleted")
    assert(tombstone.id == "task-1")
    for _, task in ipairs(list_all(fx)) do assert(task.id ~= "task-1" and task.status ~= "deleted") end
    local created = create(fx, fx.turns.root, "删除后仍可新建")
    assert(created.id == "task-257")
    assert(#list_all(fx) == 256)
end

local function test_ac_tm_008()
    local fx = boot()
    local first = create(fx, fx.turns.root, "甲")
    local events = #fx.state.events
    expect_error("TEAM_TASK_NOT_FOUND", function() create(fx, fx.turns.root, "缺边", { blocked_by = items("task-9") }) end)
    expect_error("TEAM_INVALID_ARGUMENT", function()
        create(fx, fx.turns.root, "重复", { blocked_by = items("task-1", "task-1") })
    end)
    expect_error("TEAM_TASK_DEPENDENCY_CYCLE", function()
        create(fx, fx.turns.root, "自指", { blocked_by = items("task-2") })
    end)
    assert(#fx.state.events == events and latest(fx, first.id).task.revision == 1)
    local second = create(fx, fx.turns.root, "乙", { blocked_by = items("task-1") })
    events = #fx.state.events
    expect_error("TEAM_TASK_DEPENDENCY_CYCLE", function()
        update(fx, fx.turns.root, { task_id = first.id, expected_revision = 1, action = "set_dependencies",
            blocked_by = items(second.id) })
    end)
    expect_error("TEAM_INVALID_ARGUMENT", function()
        update(fx, fx.turns.root, { task_id = second.id, expected_revision = 1, action = "set_dependencies",
            blocked_by = items(first.id, first.id) })
    end)
    expect_error("TEAM_TASK_NOT_FOUND", function()
        update(fx, fx.turns.root, { task_id = second.id, expected_revision = 1, action = "set_dependencies",
            blocked_by = items("task-9") })
    end)
    local third = create(fx, fx.turns.root, "丙")
    update(fx, fx.turns.root, { task_id = third.id, expected_revision = 1, action = "delete" })
    local revision = latest(fx, second.id).task.revision
    events = #fx.state.events
    expect_error("TEAM_TASK_NOT_FOUND", function()
        update(fx, fx.turns.root, { task_id = second.id, expected_revision = revision, action = "set_dependencies",
            blocked_by = items(third.id) })
    end)
    assert(#fx.state.events == events and latest(fx, first.id).task.revision == 1)
    assert(latest(fx, second.id).task.revision == revision and latest(fx, second.id).task.blockedBy[1] == first.id)
end

local function test_ac_tm_009()
    local fx = boot()
    local first = create(fx, fx.turns.root, "甲")
    local second = create(fx, fx.turns.root, "乙", { blocked_by = items(first.id) })
    assert(first.ready == true and second.ready == false)
    local claimed = update(fx, fx.turns.root, { task_id = first.id, expected_revision = 1, action = "claim" })
    assert(claimed.ready == false and claimed.status == "in_progress")
    local done = update(fx, fx.turns.root, { task_id = first.id, expected_revision = claimed.revision, action = "complete" })
    assert(done.ready == false and done.status == "completed")
    local events = #fx.state.events
    local read = get_task(fx, fx.turns.coder, second.id)
    local listed = unwrap(execute(fx, fx.turns.coder, "team_task_list", {}))
    assert(read.ready == true and listed.tasks[2].ready == true and listed.tasks[1].ready == false)
    assert(#fx.state.events == events)
    assert(latest(fx, first.id).task.ready == nil and latest(fx, second.id).task.ready == nil)
end

local function test_ac_tm_010()
    local fx = boot()
    local first = create(fx, fx.turns.root, "甲")
    local second = create(fx, fx.turns.root, "乙", { blocked_by = items(first.id) })
    local events = #fx.state.events
    expect_error("TEAM_TASK_BLOCKED", function()
        update(fx, fx.turns.coder, { task_id = second.id, expected_revision = 1, action = "claim" })
    end)
    assert(#fx.state.events == events and latest(fx, second.id).task.revision == 1 and latest(fx, second.id).task.status == "pending")
end

local function test_ac_tm_011()
    local fx = boot()
    local coder = create(fx, fx.turns.root, "编码")
    local reviewer = create(fx, fx.turns.root, "复查", { blocked_by = items(coder.id) })
    local events = #fx.state.events
    expect_error("TEAM_TASK_BLOCKED", function()
        update(fx, fx.turns.root, { task_id = reviewer.id, expected_revision = 1, action = "reassign", owner = "coder" })
    end)
    assert(#fx.state.events == events and latest(fx, reviewer.id).task.revision == 1)
    local claimed = update(fx, fx.turns.root, { task_id = coder.id, expected_revision = 1, action = "claim" })
    local extra = create(fx, fx.turns.root, "尚未完成")
    local blocked = update(fx, fx.turns.root, { task_id = coder.id, expected_revision = claimed.revision, action = "set_dependencies",
        blocked_by = items(extra.id) })
    events = #fx.state.events
    expect_error("TEAM_TASK_BLOCKED", function()
        update(fx, fx.turns.root, { task_id = coder.id, expected_revision = blocked.revision, action = "reassign", owner = "reviewer" })
    end)
    assert(#fx.state.events == events and latest(fx, coder.id).task.revision == blocked.revision)
    local released = update(fx, fx.turns.root, { task_id = coder.id, expected_revision = blocked.revision, action = "reassign" })
    local stored = assert_snapshot(latest(fx, coder.id), coder.id, blocked.revision + 1, "pending")
    assert(released.status == "pending" and released.owner == nil and released.revision == blocked.revision + 1)
    assert(stored.ownerId == nil and stored.ownerName == nil)
end

local function test_ac_tm_012()
    local fx = boot()
    local coder = create(fx, fx.turns.root, "编码")
    local reviewer = create(fx, fx.turns.reviewer, "复查", { blocked_by = items(coder.id) })
    expect_error("TEAM_TASK_BLOCKED", function()
        update(fx, fx.turns.reviewer, { task_id = reviewer.id, expected_revision = 1, action = "claim" })
    end)
    fx.agents.reviewer.state = "running"
    local finished = fx.subagent.stop("reviewer")
    assert(finished == true and fx.agents.reviewer.state == "idle")
    local view = get_task(fx, fx.turns.root, reviewer.id)
    assert(view.status == "pending" and view.revision == 1 and latest(fx, reviewer.id).task.status == "pending")
end

local function test_ac_tm_013()
    local fx = boot()
    local task = create(fx, fx.turns.root, "已被领走")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local events = #fx.state.events
    expect_error("TEAM_TASK_ALREADY_CLAIMED", function()
        update(fx, fx.turns.reviewer, { task_id = task.id, expected_revision = claimed.revision, action = "claim" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == claimed.revision)
    assert(latest(fx, task.id).task.ownerId == "coder")
end

local function test_ac_tm_014()
    local fx = boot()
    local task = create(fx, fx.turns.root, "同时认领")
    local outcomes = {}
    local function spawn(turn, slot)
        return coroutine.create(function()
            local is_success, result = pcall(function()
                return execute(fx, turn, "team_task_update", {
                    task_id = task.id, expected_revision = task.revision, action = "claim",
                })
            end)
            outcomes[slot] = { ok = is_success, result = result }
        end)
    end
    fx.state.hold_clock = 1
    local lead, coder = spawn(fx.turns.root, "lead"), spawn(fx.turns.coder, "coder")
    local resumed, yielded = coroutine.resume(lead)
    assert(resumed and yielded == "clock", tostring(yielded))
    resumed, yielded = coroutine.resume(coder)
    assert(resumed and yielded == "team_wait", tostring(yielded))
    resumed, yielded = coroutine.resume(lead)
    assert(resumed and yielded == nil, tostring(yielded))
    assert(coroutine.status(lead) == "dead" and coroutine.status(coder) == "dead")
    local success, winner = 0, nil
    for _, slot in ipairs({ "lead", "coder" }) do
        if outcomes[slot].ok then
            success, winner = success + 1, slot
        else
            assert(outcomes[slot].result.code == "TEAM_TASK_STALE_REVISION")
        end
    end
    assert(success == 1)
    local view = get_task(fx, fx.turns.root, task.id)
    assert(view.revision == 2 and view.status == "in_progress")
    assert(view.owner == (winner == "lead" and "lead" or "coder"))
    local revisions = 0
    for _, event in ipairs(fx.state.events) do
        if event.kind == "team/task" and event.task.id == task.id and event.task.revision == 2 then revisions = revisions + 1 end
    end
    assert(revisions == 1)
end

local function test_ac_tm_015()
    local fx = boot()
    local task = create(fx, fx.turns.root, "认领")
    fx.descriptors.coder.name = "编码员"
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local stored = assert_snapshot(latest(fx, task.id), task.id, 2, "in_progress")
    assert(claimed.status == "in_progress" and claimed.owner == "编码员" and claimed.revision == 2)
    assert(stored.ownerId == "coder" and stored.ownerName == "编码员")
    fx.descriptors.coder.name = "改名后"
    assert(get_task(fx, fx.turns.root, task.id).owner == "编码员")
    local released = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 2, action = "release" })
    local owned = Values.copy(latest(fx, task.id).task, 8)
    owned.revision, owned.status, owned.ownerId, owned.ownerName = released.revision + 1, "pending", "coder", "coder"
    fx.state.events[#fx.state.events + 1] = { kind = "team/task", session_id = "root", version = 2, teamId = "root", task = owned }
    local again = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = owned.revision, action = "claim" })
    assert(again.status == "in_progress" and again.owner == "改名后" and again.revision == owned.revision + 1)
    assert(latest(fx, task.id).session_id == "root")
end

local function test_ac_tm_038()
    local fx = boot()
    local task = create(fx, fx.turns.root, "自名认领")
    local events = #fx.state.events
    expect_error("TEAM_INVALID_ARGUMENT", function()
        execute(fx, fx.turns.coder, "team_task_update", {
            task_id = task.id, expected_revision = 1, action = "claim", owner = "reviewer",
        })
    end)
    assert(#fx.state.events == events and get_task(fx, fx.turns.root, task.id).revision == 1)
    local claimed = update(fx, fx.turns.coder, {
        task_id = task.id, expected_revision = 1, action = "claim", owner = "coder",
    })
    assert(claimed.status == "in_progress" and claimed.owner == "coder" and claimed.revision == 2)
    local lead_task = create(fx, fx.turns.root, "主会话自名")
    local lead = update(fx, fx.turns.root, {
        task_id = lead_task.id, expected_revision = 1, action = "claim", owner = "lead",
    })
    assert(lead.status == "in_progress" and lead.owner == "lead" and lead.revision == 2)
end

local function test_ac_tm_016()
    local fx = boot()
    local task = create(fx, fx.turns.root, "权限")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local events = #fx.state.events
    for _, action in ipairs({ "release", "edit", "set_dependencies", "complete", "reopen", "delete" }) do
        local arguments = { task_id = task.id, expected_revision = claimed.revision, action = action }
        if action == "edit" then arguments.subject = "越权标题" end
        if action == "set_dependencies" then arguments.blocked_by = items() end
        expect_error("TEAM_TASK_UNAUTHORIZED", function() update(fx, fx.turns.reviewer, arguments) end)
    end
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == claimed.revision)
    local edited = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "edit",
        subject = "新标题" })
    events = #fx.state.events
    expect_error("TEAM_TASK_STALE_REVISION", function()
        update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "edit", subject = "旧修订" })
    end)
    assert(#fx.state.events == events and get_task(fx, fx.turns.root, task.id).subject == "新标题")
    assert(latest(fx, task.id).task.revision == edited.revision and latest(fx, task.id).task.subject == "新标题")
    local done = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = edited.revision, action = "complete" })
    local removed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = done.revision, action = "delete" })
    events = #fx.state.events
    expect_error("TEAM_TASK_DELETED", function()
        update(fx, fx.turns.reviewer, { task_id = task.id, expected_revision = removed.revision, action = "edit", subject = "墓碑" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == removed.revision)
    assert(latest(fx, task.id).task.status == "deleted")
end

local function test_ac_tm_017()
    local fx = boot()
    local task = create(fx, fx.turns.root, "放回")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local released = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "release" })
    local stored = assert_snapshot(latest(fx, task.id), task.id, claimed.revision + 1, "pending")
    assert(released.owner == nil and released.status == "pending" and stored.ownerId == nil)
    claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = released.revision, action = "claim" })
    released = update(fx, fx.turns.root, { task_id = task.id, expected_revision = claimed.revision, action = "release" })
    stored = assert_snapshot(latest(fx, task.id), task.id, claimed.revision + 1, "pending")
    assert(released.owner == nil and stored.ownerId == nil and stored.subject == "放回")
end

local function test_ac_tm_018()
    local fx = boot()
    local task = create(fx, fx.turns.root, "原文", { description = "原说明", write_scopes = items("docs") })
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local events = #fx.state.events
    expect_error("TEAM_INVALID_ARGUMENT", function()
        update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "edit" })
    end)
    expect_error("TEAM_INVALID_ARGUMENT", function()
        update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "edit", subject = "原文" })
    end)
    assert(#fx.state.events == events)
    local edited = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "edit",
        subject = "新标题" })
    local stored = assert_snapshot(latest(fx, task.id), task.id, claimed.revision + 1, "in_progress")
    assert(edited.subject == "新标题" and edited.description == "原说明" and stored.description == "原说明")
    assert(stored.writeScopes[1] == "docs" and stored.ownerId == "coder")
    local scoped = update(fx, fx.turns.root, { task_id = task.id, expected_revision = edited.revision, action = "edit",
        write_scopes = items("lua") })
    assert(scoped.revision == edited.revision + 1 and latest(fx, task.id).task.writeScopes[1] == "lua")
    assert(latest(fx, task.id).task.subject == "新标题")
end

local function test_ac_tm_019()
    local fx = boot()
    local first = create(fx, fx.turns.root, "甲")
    local second = create(fx, fx.turns.root, "乙", { blocked_by = items(first.id) })
    local third = create(fx, fx.turns.root, "丙")
    local replaced = update(fx, fx.turns.root, { task_id = second.id, expected_revision = 1, action = "set_dependencies",
        blocked_by = items(third.id) })
    local stored = assert_snapshot(latest(fx, second.id), second.id, 2, "pending")
    assert(replaced.revision == 2 and #stored.blockedBy == 1 and stored.blockedBy[1] == third.id)
    assert(replaced.blockedBy[1] == third.id)
end

local function test_ac_tm_020()
    local fx = boot()
    local coder = create(fx, fx.turns.root, "编码")
    local reviewer = create(fx, fx.turns.root, "复查", { blocked_by = items(coder.id) })
    expect_error("TEAM_TASK_INVALID_TRANSITION", function()
        update(fx, fx.turns.root, { task_id = reviewer.id, expected_revision = 1, action = "complete" })
    end)
    local claimed = update(fx, fx.turns.coder, { task_id = coder.id, expected_revision = 1, action = "claim" })
    fx.agents.reviewer.state = "idle"
    local done = update(fx, fx.turns.coder, { task_id = coder.id, expected_revision = claimed.revision, action = "complete" })
    assert(done.status == "completed")
    assert(fx.state.calls.schedule == 0 and fx.state.calls.enqueue == 0 and fx.state.calls.queue == 0)
    assert(fx.state.calls.send == 0 and fx.state.calls.start == 0 and fx.agents.reviewer.state == "idle")
    local downstream = get_task(fx, fx.turns.root, reviewer.id)
    assert(downstream.status == "pending" and downstream.owner == nil and downstream.ready == true)
    assert(fx.state.calls.start == 0 and fx.state.calls.send == 0)
end

local function test_ac_tm_021()
    local fx = boot()
    fx.state.waiting = true
    fx.state.inbox.coder = { { text = "已在收件箱" } }
    fx.agents.coder.state = "idle"
    create(fx, fx.turns.root, "看板变更")
    local task = create(fx, fx.turns.root, "再改一条")
    update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "claim" })
    assert(fx.state.waiting == true and #fx.state.inbox.coder == 1 and fx.state.inbox.coder[1].text == "已在收件箱")
    assert(fx.state.calls.queue == 0 and fx.state.calls.schedule == 0 and fx.state.calls.enqueue == 0)
    assert(fx.agents.coder.state == "idle")
end

local function test_ac_tm_022()
    local fx = boot()
    local task = create(fx, fx.turns.root, "重开")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    local done = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "complete" })
    local reopened = update(fx, fx.turns.root, { task_id = task.id, expected_revision = done.revision, action = "reopen" })
    local stored = assert_snapshot(latest(fx, task.id), task.id, done.revision + 1, "pending")
    assert(reopened.status == "pending" and reopened.owner == nil and stored.ownerId == nil and stored.subject == "重开")
end

local function test_ac_tm_023()
    local fx = boot()
    local task = create(fx, fx.turns.root, "分派")
    local events = #fx.state.events
    local denied, issue = pcall(function()
        update(fx, fx.turns.reviewer, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "coder" })
    end)
    assert(denied == false and type(issue) == "table" and issue.code == "permission_denied")
    assert(issue.code ~= "TEAM_TASK_UNAUTHORIZED" and issue.code ~= "TEAM_LEAD_REQUIRED")
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == 1)
    expect_error("agent_not_found", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "grand" })
    end)
    expect_error("subagent_not_resumable", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "oneshot" })
    end)
    assert(latest(fx, task.id).task.revision == 1)
    local assigned = update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "coder" })
    local stored = assert_snapshot(latest(fx, task.id), task.id, 2, "in_progress")
    assert(assigned.owner == "coder" and assigned.status == "in_progress" and stored.ownerId == "coder" and stored.ownerName == "coder")
    local lead = update(fx, fx.turns.root, { task_id = task.id, expected_revision = assigned.revision, action = "reassign", owner = "lead" })
    assert(lead.status == "in_progress" and lead.owner == "lead" and latest(fx, task.id).task.ownerId == "root")
    local done = update(fx, fx.turns.root, { task_id = task.id, expected_revision = lead.revision, action = "complete" })
    events = #fx.state.events
    expect_error("TEAM_TASK_INVALID_TRANSITION", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = done.revision, action = "reassign", owner = "coder" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == done.revision)
end

local function test_ac_tm_024()
    local fx = boot(2)
    local keeper = create(fx, fx.turns.root, "还有下游")
    local downstream = create(fx, fx.turns.root, "下游", { blocked_by = items(keeper.id) })
    assert(downstream.id == "task-2")
    expect_error("TEAM_TASK_LIMIT", function() create(fx, fx.turns.root, "已满") end)
    local events = #fx.state.events
    expect_error("TEAM_TASK_HAS_DEPENDENTS", function()
        update(fx, fx.turns.root, { task_id = keeper.id, expected_revision = 1, action = "delete" })
    end)
    assert(#fx.state.events == events and latest(fx, keeper.id).task.revision == 1)
    expect_error("TEAM_TASK_LIMIT", function() create(fx, fx.turns.root, "名额仍被占用") end)
    local removed = update(fx, fx.turns.root, { task_id = downstream.id, expected_revision = 1, action = "delete" })
    assert(removed.status == "deleted")
    for _, task in ipairs(list_all(fx)) do assert(task.id ~= downstream.id) end
    assert(latest(fx, downstream.id).task.status == "deleted")
    local created = create(fx, fx.turns.root, "名额释放")
    assert(created.id == "task-3")
    local alive = list_all(fx)
    assert(#alive == 2 and alive[1].id == keeper.id and alive[2].id == "task-3")
end

local function test_ac_tm_025()
    local fx = boot()
    local events = #fx.state.events
    expect_error("TEAM_INVALID_WRITE_SCOPE", function() create(fx, fx.turns.root, "越界", { write_scopes = items("../secret") }) end)
    assert(#fx.state.events == events)
    local upper = create(fx, fx.turns.root, "上层", { write_scopes = items("./src/") })
    assert(latest(fx, upper.id).task.writeScopes[1] == "src")
    local claimed = update(fx, fx.turns.root, { task_id = upper.id, expected_revision = 1, action = "claim" })
    local lower = create(fx, fx.turns.root, "下层", { write_scopes = items("src/lib") })
    local aside = create(fx, fx.turns.root, "旁路", { write_scopes = items("src2") })
    assert(#lower.writeScopeWarnings == 1 and lower.writeScopeWarnings[1]:find(upper.id, 1, true))
    assert(#aside.writeScopeWarnings == 0 and #get_task(fx, fx.turns.root, upper.id).writeScopeWarnings == 0)
    local taken = update(fx, fx.turns.coder, { task_id = lower.id, expected_revision = 1, action = "claim" })
    assert(taken.status == "in_progress" and #taken.writeScopeWarnings == 1)
    local upper_view = get_task(fx, fx.turns.root, upper.id)
    assert(#upper_view.writeScopeWarnings == 1 and upper_view.writeScopeWarnings[1]:find(lower.id, 1, true))
    local done = update(fx, fx.turns.coder, { task_id = lower.id, expected_revision = taken.revision, action = "complete" })
    assert(#done.writeScopeWarnings == 0 and #get_task(fx, fx.turns.root, upper.id).writeScopeWarnings == 0)
    assert(claimed.status == "in_progress" and fx.state.calls.kill == 0)
end

local function test_ac_tm_026()
    local fx = boot()
    local first = create(fx, fx.turns.root, "甲")
    local second = create(fx, fx.turns.root, "乙", { blocked_by = items(first.id) })
    local third = create(fx, fx.turns.root, "丙")
    update(fx, fx.turns.root, { task_id = first.id, expected_revision = 1, action = "claim" })
    update(fx, fx.turns.unnamed, { task_id = third.id, expected_revision = 1, action = "claim" })
    for index = 4, 55 do create(fx, fx.turns.root, "填充" .. index) end
    local page = unwrap(execute(fx, fx.turns.root, "team_task_list", {}))
    assert(#page.tasks == 50 and page.nextCursor == 50)
    assert(page.tasks[1].id == "task-1" and page.tasks[2].id == "task-2" and page.tasks[10].id == "task-10")
    local rest = unwrap(execute(fx, fx.turns.root, "team_task_list", { cursor = 50 }))
    assert(#rest.tasks == 5 and rest.tasks[1].id == "task-51" and rest.nextCursor == nil)
    local wide = unwrap(execute(fx, fx.turns.root, "team_task_list", { limit = 100 }))
    assert(#wide.tasks == 55 and wide.nextCursor == nil)
    expect_error("TEAM_INVALID_ARGUMENT", function() execute(fx, fx.turns.root, "team_task_list", { limit = 101 }) end)
    expect_error("TEAM_INVALID_ARGUMENT", function()
        execute(fx, fx.turns.root, "team_task_list", { owner = "lead", unowned = true })
    end)
    local progressing = list_all(fx, { status = "in_progress" })
    assert(#progressing == 2 and progressing[1].id == first.id and progressing[2].id == third.id)
    local owned = list_all(fx, { owner = "lead" })
    assert(#owned == 1 and owned[1].owner == "lead")
    local nameless = list_all(fx, { owner = "unnamed" })
    assert(#nameless == 1 and nameless[1].owner == "unnamed" and nameless[1].id == third.id)
    assert(#list_all(fx, { unowned = true }) == 53)
    assert(#list_all(fx, { ready = false }) == 3)
    assert(#list_all(fx, { ready = true }) == 52)
    assert(second.ready == false)
end

local function test_ac_tm_027()
    local fx = boot()
    local events = #fx.state.events
    local created = create(fx, fx.turns.coder, "读取")
    local got = get_task(fx, fx.turns.reviewer, created.id)
    assert(#fx.state.events == events + 1)
    assert(got.id == created.id and got.revision == created.revision and got.subject == created.subject and got.ready == created.ready)
    events = #fx.state.events
    local edited = update(fx, fx.turns.root, { task_id = created.id, expected_revision = created.revision, action = "edit",
        description = "更新后的说明" })
    local again = get_task(fx, fx.turns.coder, created.id)
    assert(edited.revision == again.revision and edited.description == again.description and edited.description == "更新后的说明")
    assert(#fx.state.events == events + 1)
    local listed = unwrap(execute(fx, fx.turns.root, "team_task_list", {}))
    assert(listed.tasks[1].revision == edited.revision and #fx.state.events == events + 1)
end

local function test_ac_tm_028()
    local fx = boot()
    local first = fx.tools:prepare(fx.turns.coder)
    local task = create(fx, fx.turns.root, "泽塔专有标题")
    local second = fx.tools:prepare(fx.turns.reviewer)
    assert(first.policy == second.policy and first.policy == fx.tools:policy() and first.policy ~= "")
    assert(first.policy:find(task.id, 1, true) == nil and first.policy:find("泽塔专有标题", 1, true) == nil)
    assert(first.policy:find("task%-") == nil)
end

local function test_ac_tm_029()
    local fx = boot()
    local task = create(fx, fx.turns.root, "轮次")
    fx.agents.coder.state = "running"
    fx.state.inbox.coder = { { text = "已接纳", source = { message_id = "kept" } } }
    local running = nil
    for _, agent in ipairs(fx.agent:list().agents) do
        if agent.session_id == "coder" then running = agent end
    end
    assert(running.state == "running" and get_task(fx, fx.turns.root, task.id).status == "pending")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    fx.subagent.stop("coder")
    assert(fx.agents.coder.state == "idle" and #fx.state.inbox.coder == 1 and fx.state.inbox.coder[1].text == "已接纳")
    local view = get_task(fx, fx.turns.root, task.id)
    assert(view.status == "in_progress" and view.owner == "coder" and view.revision == claimed.revision)
    assert(latest(fx, task.id).task.ownerId == "coder")
end

local function test_ac_tm_030()
    local fx = boot()
    fx.state.fault = "before_store"
    expect_error("storage_error", function() create(fx, fx.turns.root, "还没写入") end)
    assert(count_kind(fx, "team/task") == 0)
    local first = create(fx, fx.turns.root, "已经可见")
    fx.state.fault, fx.state.fault_code = "after_store", "storage_error"
    expect_error("TEAM_TASK_PERSISTENCE_UNCONFIRMED", function() create(fx, fx.turns.root, "刷盘失败") end)
    local failed = fx.team:get(fx.turns.root, { task_id = "task-2" })
    assert(failed.subject == "刷盘失败" and failed.revision == 1)
    fx.state.flush_result = false
    expect_error("TEAM_TASK_PERSISTENCE_UNCONFIRMED", function() create(fx, fx.turns.root, "无人确认") end)
    assert(fx.team:get(fx.turns.root, { task_id = "task-3" }).subject == "无人确认")
    fx.state.flush_result = nil
    fx.state.fault, fx.state.fault_code = "after_store", "turn_cancelled"
    expect_error("turn_cancelled", function() create(fx, fx.turns.root, "取消在写入之后") end)
    assert(fx.team:get(fx.turns.root, { task_id = "task-4" }).subject == "取消在写入之后")
    assert(fx.team:get(fx.turns.root, { task_id = first.id }).subject == "已经可见")
    local events = #fx.state.events
    fx.turns.root.state = "cancelling"
    expect_error("turn_cancelled", function() create(fx, fx.turns.root, "取消在写入之前") end)
    assert(#fx.state.events == events)
    fx.turns.root.state = "running"
    local next_task = create(fx, fx.turns.root, "重试前先读")
    assert(next_task.id == "task-5" and fx.team:get(fx.turns.root, { task_id = "task-2" }).revision == 1)
end

local function test_ac_tm_031()
    local fx = boot()
    local receipt = fx.subagent.start()
    assert(receipt.value.kind == "activation" and receipt.value.name == "coder")
    fx.state.waiting = true
    fx.state.inbox.reviewer = { { text = "留下" } }
    local task = create(fx, fx.turns.root, "与子代理无关")
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    update(fx, fx.turns.coder, { task_id = task.id, expected_revision = claimed.revision, action = "complete" })
    local again = fx.subagent.start()
    assert(again.value.kind == "activation" and again.value.name == "coder" and again == receipt)
    assert(get_task(fx, fx.turns.root, task.id).status == "completed")
    local other = create(fx, fx.turns.root, "收工不改任务")
    fx.agents.reviewer.state = "running"
    fx.subagent.stop("reviewer")
    local sent = fx.subagent.send_message()
    assert(sent.messageId == "m-1" and get_task(fx, fx.turns.root, other.id).status == "pending")
    assert(fx.state.waiting == true and #fx.state.inbox.reviewer == 1 and fx.state.inbox.reviewer[1].text == "留下")
end

local function test_ac_tm_032()
    local fx = boot()
    local task = create(fx, fx.turns.root, "不是后台作业")
    update(fx, fx.turns.root, { task_id = task.id, expected_revision = 1, action = "claim" })
    update(fx, fx.turns.root, { task_id = task.id, expected_revision = 2, action = "complete" })
    assert(fx.state.calls.kill == 0)
    assert(fx.jobs[1].job_id == "job-7" and fx.jobs[1].status == "running")
    for _, job in ipairs(fx.jobs) do assert(job.job_id:match("^task%-") == nil) end
    assert(task.id:match("^task%-") ~= nil)
end

local function test_ac_tm_033()
    local fx = boot()
    local task = create(fx, fx.turns.root, "身份")
    local events = #fx.state.events
    fx.turns.coder.depth = 0
    expect_error("TEAM_INVALID_ARGUMENT", function()
        update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim", session_id = "root" })
    end)
    expect_error("permission_denied", function()
        update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "reassign", owner = "lead" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.revision == 1)
    local claimed = update(fx, fx.turns.coder, { task_id = task.id, expected_revision = 1, action = "claim" })
    assert(claimed.owner == "coder" and latest(fx, task.id).task.ownerId == "coder")
    events = #fx.state.events
    expect_error("agent_not_found", function()
        fx.team:create({ session_id = "ghost", state = "running" }, { subject = "伪造", description = "没有活成员" })
    end)
    fx.state.tree_state = "closing"
    expect_error("turn_cancelled", function()
        update(fx, fx.turns.root, { task_id = task.id, expected_revision = claimed.revision, action = "release" })
    end)
    assert(#fx.state.events == events and latest(fx, task.id).task.ownerId == "coder")
end

local function test_ac_tm_037()
    local fx = fixture()
    local policy = fx.tools:policy()
    local history = items({ role = "user", text = "看报错" })
    local first = fx.tools:place(history, policy)
    assert(first[1].role == "system" and first[1].text == policy)
    assert(first[2].role == "user" and first[2].text == "看报错" and #first == 2)
    assert(#history == 1 and history[1].role == "user")
    local longer = items(
        { role = "user", text = "看报错" },
        { role = "assistant", text = "" },
        { role = "tool", tool_call_id = "c1", result = { state = "succeeded" } }
    )
    local second = fx.tools:place(longer, policy)
    assert(second[1].text == first[1].text and #second == 4)
    assert(second[2].role == "user" and second[3].role == "assistant" and second[4].role == "tool")
    assert(second[#second].role ~= "system")
    local plain = fx.tools:place(history, "")
    assert(rawequal(plain, history))
end

test_ac_tm_037()
test_ac_tm_034()
test_ac_tm_035()
test_ac_tm_039()
test_ac_tm_036()
test_ac_tm_002()
test_ac_tm_003()
test_ac_tm_004()
test_ac_tm_005()
test_ac_tm_006()
test_ac_tm_007()
test_ac_tm_008()
test_ac_tm_009()
test_ac_tm_010()
test_ac_tm_011()
test_ac_tm_012()
test_ac_tm_013()
test_ac_tm_014()
test_ac_tm_015()
test_ac_tm_038()
test_ac_tm_016()
test_ac_tm_017()
test_ac_tm_018()
test_ac_tm_019()
test_ac_tm_020()
test_ac_tm_021()
test_ac_tm_022()
test_ac_tm_023()
test_ac_tm_024()
test_ac_tm_025()
test_ac_tm_026()
test_ac_tm_027()
test_ac_tm_028()
test_ac_tm_029()
test_ac_tm_030()
test_ac_tm_031()
test_ac_tm_032()
test_ac_tm_033()
print("团队任务板内部测试通过")
