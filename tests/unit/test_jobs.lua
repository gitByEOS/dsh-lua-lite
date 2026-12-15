local Values = require("cordis.values")
local host = { null = Values.null, array = Values.array }
local environment
function host.await(operation, payload)
    return environment:await(operation, payload or {})
end
package.preload["bridge.host"] = function() return host end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "错误码不符：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function fixture(options)
    options = options or {}
    local state = { serial = 0, tasks = {}, registrations = {}, settlements = {}, notifications = {},
        generations = {}, starts = 0, cancellations = 0, clock = 0 }
    local agents = { root = { session_id = "root", root_session_id = "root", depth = 0, state = "running", turn_id = "turn" },
        other = { session_id = "other", root_session_id = "other", depth = 0, state = "running" },
        child = { session_id = "child", root_session_id = "root", depth = 1, state = "running" } }
    local context = { agent = {}, session = {}, subagent = {} }
    function context:provide(name, service) self[name] = service end
    function context:effect(callback) return callback() end
    function context.agent:get(id) return agents[id] end
    function context.agent:tree(id) return { state = "open", agents = agents, root_session_id = agents[id].root_session_id } end
    function context.agent:watch_inbox(listener) state.listener = listener; return function() end end
    function context.session.descriptor(id) return id == "child" and { mode = options.mode or "continuable" } end
    function context.session.register_job(_, fields)
        if state.register_barrier then coroutine.yield("register") end
        if state.register_failure then error({ code = state.register_failure }, 0) end
        state.registrations[#state.registrations + 1] = Values.copy(fields, 32)
    end
    function context.session.settle_job(_, fields, notification)
        if state.settle_barrier then coroutine.yield("settle") end
        if state.settle_failure then error({ code = state.settle_failure }, 0) end
        state.settlements[#state.settlements + 1] = Values.copy(fields, 32)
        return notification
    end
    function context.subagent:close_job_notifications() end
    function context.subagent:notify_job(owner, notification)
        state.notifications[#state.notifications + 1] = { owner = owner, notification = notification }
    end
    function state:await(operation, payload)
        if operation == "turn.host_permission_options" then return { permission_mode = "danger-full-access", approval_policy = "ask" } end
        if operation == "turn.resource_id" then self.serial = self.serial + 1; return string.format("%032x", self.serial) end
        if operation == "turn.clock" then self.clock = self.clock + 1000000; return { time = "现在", monotonic_ns = self.clock } end
        if operation == "turn.background_start" then
            self.starts = self.starts + 1
            local token = "token-" .. self.starts
            self.tasks[token] = { operation = payload.operation, payload = payload.payload }
            return { token = token }
        end
        if operation == "turn.background_cancel" then self.cancellations = self.cancellations + 1; return true end
        if operation == "turn.background_wait" then return { state = "done" } end
        if operation == "turn.job_signal" then self.generations[payload.key] = (self.generations[payload.key] or 0) + 1; return true end
        if operation == "turn.job_generation" then return self.generations[payload.key] or 0 end
        if operation == "turn.job_wait" then
            if self.on_wait then self.on_wait(payload) end
            return { state = "timeout" }
        end
        if operation == "turn.shell_dispose" then return true end
        error("未处理宿主操作：" .. operation)
    end
    environment = state
    require("plugins.jobs").setup(context, { max_jobs_per_owner = options.maximum or 10, close_timeout_ms = 5 })
    if options.controller ~= false then context.jobs:register_controller(context) end
    local turn = { session_id = "root", root_session_id = "root", turn_id = "turn", state = "running", depth = 0 }
    return context.jobs, state, turn, context
end

local function definition(callback)
    return { kind = "task", label = "核验", run = function(job)
        return { cancel = function() end, done = function()
            job.append("stdout", "输出")
            return callback and callback(job) or { answer = 42 }
        end }
    end }
end

local function test_ac_jb_052()
    local jobs, state, turn, context = fixture({ maximum = 1 })
    turn.permission_mode = "workspace-write"
    local handlers, previous = {}, state.await
    context.tools = { register = function(_, _, definition, handler) handlers[definition.name] = handler end }
    function state:await(operation, payload)
        if operation == "turn.shell_prepare" then return { state = "available" } end
        if operation == "turn.shell_execute" then
            self.request = payload
            if payload.promote then
                return { promoted = true, stdout = "已输出", stderr = "", is_truncated = false }
            end
            return { exit_code = 0, stdout = "", stderr = "", is_truncated = false }
        end
        if operation == "turn.shell_cancel" then self.cancelled = payload.token; return true end
        return previous(self, operation, payload)
    end
    require("plugins.tool_bash").setup(context)
    local function invoke(arguments) return handlers.bash(turn, { id = "bash-call", arguments = arguments }) end
    invoke({ command = "占位", background = true })
    expect_error("job_limit_reached", function() invoke({ command = "到期" }) end)
    assert(state.cancelled == state.request.token, "名额已满必须取消没有任务标识的命令")
    assert(#jobs:list("root").jobs == 1)
end

local function test_ac_jb_051(invoke, state)
    local capped = invoke({ command = "长期限", timeout_ms = 700000 })
    assert(capped.state == "succeeded" and capped.value.exit_code == 7)
    assert(state.request.timeout_ms == 600000 and state.request.promote == true)
end

local function shell_tool_contract()
    local jobs, state, turn, context = fixture()
    turn.permission_mode = "workspace-write"
    local handlers, previous = {}, state.await
    context.tools = { register = function(_, _, definition, handler) handlers[definition.name] = handler end }
    function state:await(operation, payload)
        if operation == "turn.shell_prepare" then self.prepared = (self.prepared or 0) + 1; return { state = "available" } end
        if operation == "turn.shell_execute" then
            self.executed = (self.executed or 0) + 1
            self.request = payload
            return { exit_code = 7, stdout = "前台", stderr = "错误", is_truncated = false }
        end
        if operation == "turn.shell_cancel" then self.cancelled = payload.token; return true end
        return previous(self, operation, payload)
    end
    require("plugins.tool_bash").setup(context)
    local function invoke(arguments) return handlers.bash(turn, { id = "bash-call", arguments = arguments }) end
    expect_error("invalid_bash_arguments", function() invoke({ command = "坏\0命令" }) end)
    expect_error("invalid_bash_arguments", function() invoke({ command = "执行", timeout_ms = 0 }) end)
    assert(not state.prepared and not state.executed, "无效输入必须早于宿主探测")
    local foreground = invoke({ command = "非零结果" })
    assert(foreground.state == "succeeded" and foreground.value.exit_code == 7)
    assert(state.request.timeout_ms == 120000 and state.request.promote == true)
    assert(state.request.permission_mode == "workspace-write")
    assert(state.request.background == nil, "前台不能伪装后台资源调用")
    test_ac_jb_051(invoke, state)
    local receipt = invoke({ command = string.rep("中😀", 100), background = true }).value
    assert(state.executed == 2, "后台回执前不能执行命令")
    jobs:drive(receipt.job_id)
    assert(state.request.token == receipt.job_id and state.request.timeout_ms == nil)
    assert(state.request.background == true, "后台必须显式选择独立执行资源")
    assert(jobs:output("root", { job_id = receipt.job_id }).result.exit_code == 7)
    receipt = invoke({ command = "停止前不执行", background = true }).value
    jobs:kill("root", { job_id = receipt.job_id })
    jobs:drive(receipt.job_id)
    assert(state.executed == 3 and state.cancelled == nil)
end

local function registration_and_settlement()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition(function()
        assert(#state.registrations == 1, "执行前必须提交注册")
        return { answer = 42 }
    end))
    assert(receipt.job_id:match("^task%-%x%x%x%x%x%x%x%x%x%x%x%x%x%x%x%x$"))
    assert(#state.settlements == 0 and jobs:list("root").jobs[1].status == "running")
    jobs:drive(receipt.job_id)
    jobs:drive(receipt.job_id)
    assert(#state.settlements == 1 and #state.notifications == 1)
    local notification = state.notifications[1].notification
    assert(notification.source.kind == "job" and notification.source.message_id == "job:" .. receipt.job_id)
    local result = jobs:output("root", { job_id = receipt.job_id })
    assert(result.status == "completed" and result.result.answer == 42 and result.stdout.text == "输出")
    assert(jobs:output("root", { job_id = receipt.job_id }).result == nil)
    assert(jobs:observe("root", { job_id = receipt.job_id }).result.answer == 42)
    jobs:append(receipt.job_id, "stdout", "迟到")
    assert(jobs:observe("root", { job_id = receipt.job_id }).stdout.text == "输出")
end

local function admission_and_foreign_owner()
    local jobs, state, turn = fixture({ controller = false })
    expect_error("job_controller_unavailable", function() jobs:start(turn, definition()) end)
    assert(state.serial == 0 and #state.registrations == 0)
    jobs = fixture({ mode = "one-shot" })
    expect_error("job_owner_not_resumable", function()
        jobs:start({ session_id = "child", state = "running" }, definition())
    end)
    jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition())
    expect_error("job_foreign_session", function() jobs:output("other", { job_id = receipt.job_id, wait_ms = 100 }) end)
    expect_error("job_foreign_session", function() jobs:observe("other", { job_id = receipt.job_id }) end)
    expect_error("job_foreign_session", function() jobs:kill("other", { job_id = receipt.job_id }) end)
    assert(state.cancellations == 0 and jobs:list("root").jobs[1].status == "running")
    expect_error("job_not_found", function() jobs:output("root", { job_id = "old-id" }) end)
end

local function constructor_and_storage_failure()
    local jobs, state, turn = fixture({ maximum = 1 })
    expect_error("job_constructor_yielded", function()
        jobs:start(turn, { kind = "task", label = "错误", run = function() host.await("turn.clock"); coroutine.yield() end })
    end)
    state.register_failure = "storage_append_failed"
    expect_error("storage_append_failed", function() jobs:start(turn, definition()) end)
    assert(state.starts == 0 and #state.settlements == 0)
    state.register_failure = nil
    jobs:start(turn, definition())
    expect_error("job_limit_reached", function() jobs:start(turn, definition()) end)
end

local function concurrent_reservations()
    local jobs, state, turn = fixture()
    for _ = 1, 9 do jobs:start(turn, definition()) end
    state.register_barrier = true
    local pending = coroutine.create(function() return jobs:start(turn, definition()) end)
    assert(coroutine.resume(pending))
    expect_error("job_limit_reached", function() jobs:start(turn, definition()) end)
    state.register_barrier = nil
    assert(coroutine.resume(pending))
    assert(#state.registrations == 10)
end

local function kill_and_result_wait()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition())
    jobs:kill("root", { job_id = receipt.job_id, reason = "停止" })
    assert(jobs:list("root").jobs[1].status == "stopping")
    jobs:drive(receipt.job_id)
    assert(jobs:list("root").jobs[1].status == "killed")
    assert(state.settlements[1].producer_reported and state.settlements[1].cause == "killed")
    jobs, state, turn = fixture()
    receipt = jobs:start(turn, definition())
    state.on_wait = function() state.listener("root", { source = { kind = "agent-message" } }) end
    local output = jobs:output("root", { job_id = receipt.job_id, wait_ms = 100 }, turn)
    assert(output.status == "running" and output.result == nil and state.cancellations == 0)
    jobs:drive(receipt.job_id)
    assert(jobs:output("root", { job_id = receipt.job_id }).result.answer == 42)
end

local function close_seals_admission()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition())
    state.on_wait = function() jobs:drive(receipt.job_id) end
    jobs:close_owner("root", "owner_disposed")
    assert(state.settlements[1].cause == "owner_disposed")
    expect_error("job_owner_closed", function() jobs:start(turn, definition()) end)
    assert(#state.notifications == 0, "关闭不得再唤醒模型")
end

local function session_job_facts()
    local state = { batches = {}, serial = 0 }
    function state:await(operation)
        if operation == "turn.clock" then return { time = "现在", monotonic_ns = 0 } end
        if operation == "turn.storage_frame" then return true end
        error("会话测试不应调用：" .. operation)
    end
    environment = state
    local context = { session_persistence = {} }
    function context:provide(name, service) self[name] = service end
    function context.session_persistence:create(header)
        return { header = header, append = function(_, events)
            state.batches[#state.batches + 1] = Values.copy(events, 64)
            for _, event in ipairs(events) do state.serial = state.serial + 1; event.event_id = state.serial end
            return events
        end, flush = function() return true end }
    end
    require("plugins.session").setup(context)
    context.session.register({ session_id = "root", root_session_id = "root", depth = 0 })
    local turn = { session_id = "root", root_session_id = "root" }
    context.session.register_job(turn, { job_id = "task-id", owner = "root" })
    local message = { text = "已完成", source = { kind = "job", message_id = "job:task-id", job_id = "task-id" } }
    context.session.settle_job(turn, { job_id = "task-id", status = "completed" }, message)
    assert(#state.batches[2] == 2 and state.batches[2][1].kind == "job/settled")
    assert(state.batches[2][2].kind == "inbox_pending")
    assert(#context.session.history("root").messages == 0, "任务事实不得直接入消息面")
    local completed, inbox = context.session.inbox(turn, context.session.pending("root")[1])
    assert(completed.kind == "job_completed" and inbox.kind == "inbox")
    assert(#context.session.pending("root") == 0)
    for _, event in ipairs(context.session.raw_events("root")) do assert(event.kind ~= "subagent_completed") end
end

local function continuable_job_notification()
    local context = { session_persistence = {} }
    local state = { serial = 0, activations = {}, wakes = {}, clock = 0 }
    function context:provide(name, service) self[name] = service end
    function context.session_persistence:append_batch(events)
        for _, event in ipairs(events) do state.serial = state.serial + 1; event.event_id = state.serial end
        return events
    end
    function context.session_persistence:flush() return true end
    function context.session_persistence:create(header)
        return { header = header, append = function(_, events)
            for _, event in ipairs(events) do state.serial = state.serial + 1; event.event_id = state.serial end
            return events
        end, flush = function() return true end }
    end
    function state:await(operation, payload)
        if operation == "turn.host_permission_options" then return { permission_mode = "danger-full-access", approval_policy = "ask" } end
        if operation == "turn.clock" then self.clock = self.clock + 1; return { time = "现在", monotonic_ns = self.clock } end
        if operation == "turn.storage_frame" or operation == "turn.agent_notify" then return true end
        if operation == "turn.agent_wake" then self.wakes[#self.wakes + 1] = payload.session_id; return { state = "accepted" } end
        if operation == "turn.child_identity" then
            local index = #self.activations + 1
            return { session_id = payload.session_id, root_session_id = "root", parent_session_id = "root",
                parent_turn_id = "notify-" .. index, parent_call_id = payload.call_id,
                run_id = "new-run-" .. index, turn_id = "new-turn-" .. index, depth = 1 }
        end
        if operation == "turn.child_start" then self.activations[#self.activations + 1] = payload; return { state = "accepted" } end
        error("通知测试不应调用：" .. operation)
    end
    environment = state
    require("plugins.session").setup(context)
    require("plugins.agent").setup(context)
    require("plugins.subagent").setup(context, { max_active_subagents = 1 })
    context.agent:admit({ session_id = "root", root_session_id = "root", turn_id = "parent", depth = 0 })
    local function prepare_child(id)
        local identity = { session_id = id, root_session_id = "root", parent_session_id = "root",
            parent_turn_id = "parent", parent_call_id = "initial-" .. id,
            run_id = "old-" .. id, turn_id = "old-turn-" .. id, depth = 1 }
        context.session.register_child(identity, { mode = "continuable", provider = "spawn", name = id, permission_mode = "read-only" })
        context.agent:register_child(identity)
        local turn = { session_id = id, root_session_id = "root" }
        local message = { text = "任务已结束", source = { kind = "job", message_id = "job:" .. id, job_id = id } }
        context.session.settle_job(turn, { job_id = id, status = "completed" }, message)
        return message
    end
    local first, second = prepare_child("worker"), prepare_child("another")
    assert(context.subagent:notify_job("worker", first))
    assert(#state.activations == 1 and context.agent:get("worker").run_id == "new-run-1")
    assert(context.agent:get("worker").run_id ~= "old-worker")
    assert(not context.subagent:notify_job("another", second), "容量不足只能保留待通知")
    assert(#state.activations == 1)
    local target = context.agent:get("worker")
    local turn = { session_id = "worker", root_session_id = "root", turn_id = "new-turn-1" }
    context.session.inbox(turn, target.inbox[1])
    context.agent:acknowledge("worker", first.source.message_id)
    target.state = "idle"
    assert(context.subagent:complete("new-run-1", { state = "succeeded", text = "完成" }))
    assert(#state.activations == 2 and context.agent:get("another").run_id == "new-run-2")
    for _, event in ipairs(context.session.raw_events("worker")) do
        assert(not (event.source and event.source.kind == "agent-message"), "通知不得复制为代理消息")
    end
    context.subagent:close_job_notifications()
    assert(not context.subagent:notify_job("another", second))
end

local function failed_settlement_and_late_done()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition())
    state.settle_failure = "storage_commit_unknown"
    expect_error("storage_commit_unknown", function() jobs:drive(receipt.job_id) end)
    assert(#state.notifications == 0 and #state.settlements == 0)
    assert(jobs:list("root").jobs[1].status == "running", "存储失败不能发布假终态")
    state.settle_failure = nil
    jobs:drive(receipt.job_id)
    assert(#state.settlements == 0, "提交未知不能自动重写")
    expect_error("job_cleanup_failed", function() jobs:close_owner("root") end)
end

local function cancellation_hook_boundaries()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, { kind = "task", label = "取消失败", run = function()
        return { cancel = function() error("取消失败") end, done = function() return {} end }
    end })
    jobs:kill("root", { job_id = receipt.job_id })
    jobs:drive(receipt.job_id)
    assert(state.settlements[1].status == "failed" and state.settlements[1].producer_reported == false)
    jobs, state, turn = fixture()
    receipt = jobs:start(turn, { kind = "task", label = "取消挂起", run = function()
        return { cancel = function() coroutine.yield("cancel") end, done = function() return {} end }
    end })
    jobs:kill("root", { job_id = receipt.job_id })
    jobs:drive(receipt.job_id)
    expect_error("job_cleanup_failed", function() jobs:close_owner("root") end)
    assert(state.settlements[1].status == "failed" and not state.settlements[1].producer_reported)
    assert(#state.settlements == 1)
end

local function test_ac_jb_035()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, { kind = "task", label = "清理失败", run = function()
        return { cancel = function() end, done = function()
            coroutine.yield("executing")
            error({ code = "shell_cleanup_failed" }, 0)
        end }
    end })
    local executing = coroutine.create(function() jobs:drive(receipt.job_id) end)
    assert(coroutine.resume(executing))
    jobs:kill("root", { job_id = receipt.job_id })
    assert(coroutine.resume(executing))
    assert(state.settlements[1].status == "failed" and not state.settlements[1].producer_reported)
    assert(state.settlements[1].detail.code == "shell_cleanup_failed")
    expect_error("job_owner_closed", function() jobs:start(turn, definition()) end)
    expect_error("job_cleanup_failed", function() jobs:close_owner("root") end)
end

local function close_inflight_registration()
    local jobs, state, turn = fixture()
    state.register_barrier = true
    local starting = coroutine.create(function() return jobs:start(turn, definition()) end)
    assert(coroutine.resume(starting))
    state.on_wait = function()
        state.register_barrier = nil
        local is_success, receipt = coroutine.resume(starting)
        assert(is_success)
        state.on_wait = function() jobs:drive(receipt.job_id) end
    end
    jobs:close_owner("root")
    assert(#state.registrations == 1 and #state.settlements == 1)
    assert(state.settlements[1].cause == "owner_disposed")
end

local function bounded_close_and_transaction()
    local jobs, state, turn = fixture()
    local receipt = jobs:start(turn, definition(function() coroutine.yield("producer"); return {} end))
    local worker = coroutine.create(function() jobs:drive(receipt.job_id) end)
    assert(coroutine.resume(worker))
    expect_error("job_cleanup_failed", function() jobs:close_owner("root") end)
    assert(state.settlements[1].producer_reported == false)
    assert(coroutine.resume(worker))
    assert(#state.settlements == 1, "迟到done不能二次结算")
    jobs, state, turn = fixture()
    receipt = jobs:start(turn, definition())
    state.settle_barrier = true
    worker = coroutine.create(function() jobs:drive(receipt.job_id) end)
    assert(coroutine.resume(worker))
    local cancellations = state.cancellations
    state.on_wait = function()
        assert(state.cancellations == cancellations, "结算事务不可被取消")
        state.settle_barrier = nil
        assert(coroutine.resume(worker))
    end
    jobs:close_owner("root")
    assert(#state.settlements == 1 and state.settlements[1].status == "completed")
end

if arg[1] == "test_ac_jb_035" then
    test_ac_jb_035()
else
    assert(arg[1] == nil, "未知后台任务测试节点")
    registration_and_settlement()
    shell_tool_contract()
    test_ac_jb_052()
    session_job_facts()
    continuable_job_notification()
    failed_settlement_and_late_done()
    bounded_close_and_transaction()
    close_inflight_registration()
    cancellation_hook_boundaries()
    test_ac_jb_035()
    admission_and_foreign_owner()
    constructor_and_storage_failure()
    concurrent_reservations()
    kill_and_result_wait()
    close_seals_admission()
end
print("后台任务单测通过")
