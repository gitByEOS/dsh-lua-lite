local Values = require("cordis.values")
local dispatch
local host = { null = Values.null, array = Values.array }
function host.await(operation, input)
    if operation == "turn.host_permission_options" or operation == "turn.permission_options" then
        return { permission_mode = "danger-full-access", approval_policy = "ask" }
    end
    if operation == "turn.shell_dispose" or operation == "turn.job_signal" then return true end
    return dispatch(operation, input)
end
package.preload["bridge.host"] = function() return host end
local Loader = require("cordis.loader")
local Context = require("cordis.context")
local Fiber = require("cordis.fiber")

local function memory_persistence()
    local serial, sequences = 0, {}
    local function append(events)
        for _, event in ipairs(events) do
            serial = serial + 1
            sequences[event.session_id] = (sequences[event.session_id] or 0) + 1
            event.event_id, event.seq = serial, sequences[event.session_id]
        end
        return events
    end
    return {
        info = function() return { project_id = "lua-unit-project" } end,
        flush = function() return true end,
        append_batch = function(_, events) return append(events) end,
        create = function(_, header)
            return { header = header, append = function(_, events) return append(events) end,
                flush = function() return true end, close = function() return true end }
        end,
    }
end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "应拒绝：" .. code .. "，实际：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function fixture(options)
    options = options or {}
    local catalog = require("profiles.backend")
    catalog.plugins["session-persistence-sqlite"] = { setup = function(ctx)
        ctx:provide("session_persistence", memory_persistence())
    end }
    local frames, children, wakes, queues, inputs = {}, {}, {}, {}, {}
    local identity, sequence, clock, loader = nil, 0, 0, nil
    local response = options.response or function(request)
        if request.session_id ~= "root" then return "子结果" end
        local messages = request.messages
        for _, message in ipairs(messages) do
            if message.source then return "通知已处理" end
        end
        if #messages > 1 then return "父先完成" end
        return { text = "启动子任务", calls = host.array({ { id = "launch", name = "subagent",
            arguments = { description = "提取", prompt = "独立任务", name = "worker" } } }) }
    end
    if options.policy then
        catalog.plugins["permission-policy"] = { setup = function(ctx) ctx:provide("permission_policy", options.policy) end }
    else
        catalog.plugins["permission-policy"] = require("plugins.permission_policy")
    end
    catalog.plugins.llm = { setup = function(ctx)
        ctx:provide("llm", function(request)
            inputs[#inputs + 1] = Values.copy(request, 64)
            return response(request)
        end)
    end }
    local function invoke(operation, input, current)
        local previous = identity
        identity = current or { session_id = "control", turn_id = "control" }
        local is_success, result = pcall(function()
            return loader:run(function(ctx) return ctx.application(operation, input) end)
        end)
        identity = previous
        if not is_success then error(result, 0) end
        return result
    end
    local function start_child(request)
        local result = invoke(request.is_continuation and "continue_agent" or "start_turn",
            { prompt = request.prompt, session_id = request.is_continuation and request.identity.session_id or host.null }, request.identity)
        invoke("complete_child", { run_id = request.identity.run_id, result = result }, request.identity)
        return result
    end
    dispatch = function(operation, input)
        if operation == "turn.identity" then return Values.copy(identity, 32) end
        if operation == "turn.clock" then clock = clock + 1000000; return { time = "现在", monotonic_ns = clock } end
        if operation == "turn.storage_frame" or operation == "turn.agent_notify" then return true end
        if operation == "turn.frame" then frames[#frames + 1] = Values.copy(input, 64); return true end
        if operation == "turn.control" or operation == "turn.model_close" or operation == "turn.tool_close" then return host.null end
        if operation == "turn.model_options" then return {} end
        if operation == "turn.tool_limits" then return { max_parallel_tool_calls = 8, max_batch_tool_calls = 64 } end
        if operation == "turn.user_rules" then return "" end
        if operation == "turn.skill_catalog" then return "" end
        if operation == "turn.agent_instructions" then return "" end
        if operation == "turn.tool_capabilities" then return {} end
        if operation == "turn.child_identity" then
            if options.on_child_identity then options.on_child_identity(invoke) end
            sequence = sequence + 1
            return { session_id = "child-" .. sequence, turn_id = "child-turn-" .. sequence,
                root_session_id = "root", root_turn_id = "root-turn", depth = 1, run_id = "run-" .. sequence,
                parent_session_id = identity.session_id, parent_turn_id = identity.turn_id, parent_call_id = input.call_id }
        end
        if operation == "turn.child_start" then
            children[#children + 1] = input
            if options.on_child_start then options.on_child_start(invoke) end
            if options.is_early_child then start_child(input) end
            return { state = "accepted" }
        end
        if operation == "turn.agent_wake" then wakes[#wakes + 1] = input.session_id; return { state = "accepted" } end
        if operation == "turn.tool_start" then
            local result = invoke("execute_tool", input, identity)
            queues[identity.turn_id] = queues[identity.turn_id] or {}
            table.insert(queues[identity.turn_id], { id = input.id, result = result })
            return true
        end
        if operation == "turn.tool_next" then return table.remove(queues[identity.turn_id], 1) end
        if operation == "turn.child_wait" then return { state = "settled" } end
        if operation == "turn.tree_wait" then return { state = "settled" } end
        if operation == "turn.tree_state" then return { is_settled = true } end
        if operation == "turn.signal" or operation == "turn.stop_driver" then return true end
        error("未知宿主操作：" .. operation)
    end
    loader = Loader.new(catalog)
    local overlay = options.overlay or {
        { op = "replace", id = "agent-team", plugin = "agent-team", config = { defaultEnabled = false } },
    }
    assert(loader:update({ profile = "backend", caller_overlay = overlay }))
    local is_ready, issue = loader:step()
    assert(is_ready, type(issue) == "table" and issue.code or tostring(issue))
    return { invoke = invoke, children = children, wakes = wakes, inputs = inputs, frames = frames,
        start = function() return invoke("start_turn", { prompt = "父任务", session_id = host.null },
            { session_id = "root", turn_id = "root-turn", root_session_id = "root", depth = 0 }) end,
        start_child = start_child,
        continue = function() return invoke("continue_agent", { session_id = "root", prompt = "" },
            { session_id = "root", turn_id = "inbox-turn", root_session_id = "root", depth = 0 }) end,
        services = function(callback) return loader:run(callback) end,
        close = function() assert(loader:close()) end }
end

local function asynchronous_receipt()
    local test = fixture()
    local result = test.start()
    assert(result.text == "父先完成" and #test.children == 1 and #test.wakes == 0,
        "父轮次结果不符：" .. tostring(result.text) .. " / " .. tostring(result.code) .. " / " .. #test.children)
    local activation = test.invoke("get_delegation", { parent_session_id = "root", parent_turn_id = "root-turn", call_id = "launch" })
    assert(activation.state == "running" and activation.name == "worker")
    local messages = test.inputs[2].messages
    assert(messages[3].result.state == "succeeded" and messages[3].result.value.kind == "activation")
    assert(messages[3].result.value.name == "worker" and messages[3].result.value.text == nil)
    local child = test.start_child(test.children[1])
    assert(child.text == "子结果" and #test.wakes == 1)
    local child_messages = test.inputs[3].messages
    assert(#child_messages == 1 and child_messages[1].role == "user")
    assert(child_messages[1].text:find("独立任务", 1, true))
    local source = child_messages[1].source
    assert(source.kind == "agent-message" and source.message_id)
    assert(source.sender_session_id == "root" and source.sender_name == "lead")
    assert(source.target_session_id == activation.child_session_id)
    test.services(function(ctx) assert(ctx.session.descriptor(activation.child_session_id).mode == "continuable") end)
    assert(test.continue().text == "通知已处理")
    local history = test.invoke("agent_history", { session_id = "root" })
    assert(#history.turns == 2 and history.messages[5].source.kind == "subagent")
    assert(history.messages[5].source.child_session_id == "child-1")
    local settled = test.invoke("wait", { session_id = "root" })
    assert(settled.turn_id == "inbox-turn" and settled.root_session_id == "root")
    expect_error("agent_not_scheduled", test.continue)
    test.close()
end

local function early_notification_pairing()
    local test = fixture({ is_early_child = true })
    assert(test.start().text == "通知已处理")
    assert(#test.wakes == 0)
    local messages = test.inputs[#test.inputs].messages
    assert(messages[2].role == "assistant" and messages[3].role == "tool" and messages[4].source.kind == "subagent")
    local history = test.invoke("agent_history", { session_id = "root" })
    local tool_result, inbox
    for index, fact in ipairs(history.events) do
        if fact.kind == "tool_result" then tool_result = index end
        if fact.kind == "inbox" then inbox = index end
    end
    assert(tool_result < inbox)
    test.close()
end

local function service_fixture(config)
    local root = Context.new()
    root:provide("session_persistence", memory_persistence())
    assert(Fiber.new(root, { session_persistence = true }, require("plugins.session").setup).state == "active")
    assert(Fiber.new(root, { session = true }, require("plugins.agent").setup).state == "active")
    assert(Fiber.new(root, { agent = true, session = true }, function(ctx)
        require("plugins.subagent").setup(ctx, config)
    end).state == "active")
    local children, calls, sequence = {}, {}, 0
    dispatch = function(operation, input)
        calls[#calls + 1] = operation
        if operation == "turn.child_identity" then
            sequence = sequence + 1
            return { session_id = "child-" .. sequence, turn_id = "child-turn-" .. sequence, run_id = "run-" .. sequence,
                root_session_id = "root", depth = 1, parent_session_id = "root", parent_turn_id = "turn", parent_call_id = input.call_id }
        end
        if operation == "turn.child_start" then children[#children + 1] = input; return { state = "accepted" } end
        if operation == "turn.agent_wake" then return { state = "accepted" } end
        if operation == "turn.clock" then return { time = "现在", monotonic_ns = 1 } end
        if operation == "turn.storage_frame" or operation == "turn.agent_notify" then return true end
        error("未知服务操作：" .. operation)
    end
    assert(Fiber.new(root, { subagent = true, agent = true }, require("plugins.subagent_spawn_in_process").setup).state == "active")
    assert(root.subagent:provider_mode("spawn") == "continuable")
    local agent = root.agent:admit({ session_id = "root", turn_id = "turn", depth = 0 }, host.null)
    local turn = { session_id = "root", root_session_id = "root", turn_id = "turn", state = "running" }
    local function start(name)
        return root.subagent:start("spawn", turn, { id = name, arguments = { name = name, description = "任务", prompt = "输入" } })
    end
    return root, turn, start, children, agent, calls
end

local function finish_child_turn(root, identity)
    local child = root.agent:admit(identity, identity.session_id, true)
    local turn = root.session.admit({ session_id = child.session_id }, identity)
    root.session.begin(turn, {}, "lua-unit-project", true)
    for _, notification in ipairs(root.agent:pending(child.session_id)) do
        root.session.inbox(turn, notification)
        root.agent:acknowledge(child.session_id, notification.source.message_id)
    end
    root.session.finish(turn, "succeeded", nil, "已接纳初始任务")
    root.agent:finish(child, { state = "succeeded" })
end

local function limits_and_cleanup()
    local root, turn, start, children = service_fixture()
    for index = 1, 8 do assert(start("worker-" .. index).state == "succeeded") end
    expect_error("subagent_active_limit", function() start("excess") end)
    assert(root.agent:tree("root").active_subagents == 8)
    assert(not root.subagent:complete("run-1", { state = "succeeded", text = "仍有初始消息" }))
    assert(root.agent:tree("root").active_subagents == 8)
    finish_child_turn(root, children[1].identity)
    assert(root.subagent:complete("run-1", { state = "succeeded", text = "结果" }))
    assert(not root.subagent:complete("run-1", { state = "succeeded", text = "重复" }))
    assert(start("replacement").state == "succeeded")
    expect_error("subagent_active_limit", function() start("excess") end)
    root.agent:admit({ session_id = "child-1", turn_id = "child-turn", run_id = "run-1", root_session_id = "root", depth = 1 }, host.null)
    expect_error("subagent_depth_limit", function()
        root.subagent:start("spawn", { session_id = "child-1", turn_id = "child-turn", state = "running" },
            { id = "nested", arguments = { name = "nested", description = "嵌套", prompt = "不允许" } })
    end)
    finish_child_turn(root, children[2].identity)
    assert(root.subagent:complete("run-2", { state = "cancelled", code = "turn_cancelled" }))
    turn.turn_id = "another-turn"
    assert(start("another").state == "succeeded")
    local selected = root.subagent:stop("root", "turn")
    assert(#selected == 7 and root.agent:tree("root").state == "open")
    turn.turn_id = "turn"
    expect_error("turn_cancelled", function() start("closed-source") end)
    turn.turn_id = "another-turn"
    assert(root.subagent:admit({ session_id = "child-10", run_id = "run-10" }))
    root.subagent:stop("root")
    assert(not root.subagent:admit({ session_id = "child-10", run_id = "run-10" }))
    expect_error("turn_cancelled", function() start("after-stop") end)
end

local function provider_lifecycle()
    local root = Context.new()
    root:provide("session_persistence", memory_persistence())
    assert(Fiber.new(root, { session_persistence = true }, require("plugins.session").setup).state == "active")
    assert(Fiber.new(root, { session = true }, require("plugins.agent").setup).state == "active")
    assert(Fiber.new(root, { agent = true, session = true }, require("plugins.subagent").setup).state == "active")
    assert(Fiber.new(root, {}, require("plugins.tools").setup).state == "active")
    assert(Fiber.new(root, { tools = true, subagent = true }, require("plugins.tool_subagent").setup).state == "active")
    assert(Fiber.new(root, { tools = true, subagent = true, agent = true },
        require("plugins.tool_subagent_control").setup).state == "active")
    assert(root.tools:get(root, "subagent") == nil)
    local control = root.tools:get(root, "send_message")
    assert(control.executor.kind == "lua" and control.input_schema.additionalProperties == false)
    assert(control.input_schema.properties.agent.type == "string" and control.input_schema.properties.message.type == "string")
    local provider = Fiber.new(root, { subagent = true, agent = true }, require("plugins.subagent_spawn_in_process").setup)
    assert(provider.state == "active" and root.tools:get(root, "subagent").executor.kind == "lua")
    assert(root.subagent:provider_mode("spawn") == "continuable")
    assert(root.tools:get(root, "subagent").description:find("send_message", 1, true))
    assert(provider:dispose())
    assert(root.tools:get(root, "subagent") == nil and root.tools:get(root, "send_message") ~= nil)
    local once = Fiber.new(root, { subagent = true }, function(ctx)
        ctx.subagent:register_provider(ctx, "spawn", { start = function() return { state = "accepted" } end })
    end)
    assert(once.state == "active" and root.subagent:provider_mode("spawn") == "one-shot")
    local description = root.tools:get(root, "subagent").description
    assert(description:find("只执行一次任务", 1, true) and not description:find("send_message", 1, true))
    assert(once:dispose() and root.tools:get(root, "subagent") == nil)
end

local function native_identity()
    local test = fixture()
    expect_error("native_tool_not_bound", function()
        test.invoke("execute_tool", { id = "fake", name = "subagent", arguments = {} },
            { session_id = "root", turn_id = "root-turn" })
    end)
    test.start()
    expect_error("native_tool_not_bound", function()
        test.invoke("execute_tool", { id = "launch", name = "subagent", arguments = {} },
            { session_id = "root", turn_id = "root-turn" })
    end)
    test.close()
end

local function configured_capacity_and_permission()
    local root, _, start, children = service_fixture({ max_active_subagents = 1, permission_mode = "read-only" })
    start("first")
    assert(children[1].permission_mode == "read-only")
    expect_error("subagent_active_limit", function() start("second") end)
    assert(root.agent:tree("root").active_subagents == 1)
end

local function completion_waits_for_cleanup()
    local test = fixture()
    test.start()
    local request = test.children[1]
    local result = test.invoke("continue_agent", { prompt = request.prompt, session_id = request.identity.session_id }, request.identity)
    test.services(function(ctx) assert(ctx.agent:tree("root").active_subagents == 1) end)
    assert(#test.wakes == 0)
    test.invoke("complete_child", { run_id = request.identity.run_id, result = result }, request.identity)
    test.services(function(ctx) assert(ctx.agent:tree("root").active_subagents == 0) end)
    assert(#test.wakes == 1)
    assert(not test.invoke("complete_child", { run_id = request.identity.run_id, result = result }, request.identity))
    expect_error("invalid_child_identity", function()
        test.invoke("complete_child", { run_id = request.identity.run_id, result = result },
            { session_id = "root", turn_id = "root-turn" })
    end)
    test.close()
end

local function interrupt_preserves_children()
    local test = fixture({ on_child_start = function(invoke)
        assert(invoke("interrupt_agent", { session_id = "root" }))
    end })
    assert(test.start().state == "cancelled")
    assert(test.start_child(test.children[1]).state == "succeeded")
    assert(test.continue().text == "通知已处理")
    test.close()
end

local function pending_creation_cancelled()
    local test = fixture({ on_child_identity = function(invoke)
        invoke("interrupt_agent", { session_id = "root" })
    end })
    assert(test.start().state == "cancelled" and #test.children == 0)
    local activation = test.invoke("get_delegation", { parent_session_id = "root", parent_turn_id = "root-turn", call_id = "launch" })
    assert(activation.state == "settled" and activation.result.state == "cancelled")
    test.services(function(ctx) assert(ctx.subagent:is_settled("root")) end)
    test.close()
end

local function closed_tree_rejects_unstarted_child()
    local test = fixture()
    test.start()
    test.services(function(ctx) ctx.subagent:stop("root") end)
    local model_count = #test.inputs
    assert(test.start_child(test.children[1]).state == "cancelled")
    assert(#test.inputs == model_count and #test.wakes == 0)
    test.services(function(ctx) assert(ctx.subagent:is_settled("root")) end)
    assert(test.continue().state == "cancelled")
    test.close()
end

local function creation_ceiling_rejects_before_reservation()
    local root, turn, start, children, _, calls = service_fixture({
        permission_mode = "workspace-write", max_active_subagents = 1 })
    turn.permission_mode = "read-only"
    expect_error("permission_denied", function() start("worker") end)
    expect_error("permission_denied", function() start("worker") end)
    assert(#children == 0 and root.agent:tree("root").active_subagents == 0)
    assert(#root.session.catalog("root") == 0 and root.session.header("child-1") == nil)
    for _, operation in ipairs(calls) do
        assert(operation ~= "turn.child_identity" and operation ~= "turn.child_start")
    end
    turn.permission_mode = "workspace-write"
    assert(start("writer").state == "succeeded")
    assert(children[1].permission_mode == "workspace-write" and root.agent:tree("root").active_subagents == 1)
end

local function rejected_creation_is_not_continuable()
    local root, _, _, children = service_fixture({ max_active_subagents = 1 })
    local identity = { session_id = "child-rejected", turn_id = "child-turn", run_id = "run-rejected",
        root_session_id = "root", depth = 1, parent_session_id = "root",
        parent_turn_id = "turn", parent_call_id = "rejected-call" }
    root.session.register_child(identity, { name = "worker", description = "任务", prompt = "输入",
        permission_mode = "workspace-write", mode = "continuable", provider = "spawn" })
    root.session.reject_activation(identity)
    root.agent:register_child(identity)
    expect_error("subagent_not_resumable", function()
        root.subagent:send_message(root.agent:get("root"), { agent = "worker", message = "不得恢复被拒创建" }, "resume-call")
    end)
    assert(#children == 0 and root.agent:tree("root").active_subagents == 0)
    assert(root.session.descriptor("child-rejected").mode == "continuable")
    assert(#root.session.catalog("root") == 1)
    local kept = false
    for _, event in ipairs(root.session.raw_events("child-rejected")) do
        if event.kind == "activation_rejected" and event.run_id == "run-rejected" then kept = true end
    end
    assert(kept)
end

local function test_ac_sa_047()
    local _, _, start = service_fixture()
    expect_error("invalid_subagent_name", function() start(nil) end)
    expect_error("invalid_subagent_name", function() start("调查源码") end)
    local result = start("trace-chain")
    assert(result.state == "succeeded" and result.value.name == "trace-chain")
end

local function underscore_name_starts()
    local _, _, start = service_fixture()
    local result = start("repo_investigator")
    assert(result.state == "succeeded" and result.value.name == "repo_investigator")
end

local function initial_delivery_guidance()
    local test = fixture()
    test.start()
    test.start_child(test.children[1])
    local text = test.inputs[3].messages[1].text
    assert(text:find("结果和相关证据", 1, true))
    assert(text:find("最后动作", 1, true))
    local descriptor = test.services(function(ctx) return ctx.tools:get(ctx, "subagent") end)
    assert(descriptor.input_schema.properties.name.description:find("下划线", 1, true))
    assert(descriptor.description:find("最终回答", 1, true))
    test.close()
end

local function closing_text_follows_last_action()
    for _, order in ipairs({ { "send_message", "list_agents" }, { "list_agents", "send_message" },
        { "send_message", "unknown_tool" } }) do
        local child_step = 0
        local test = fixture({ response = function(request)
            if request.session_id == "root" then
                if #request.messages == 1 then
                    return { text = "", calls = host.array({ { id = "launch", name = "subagent",
                        arguments = { name = "worker", description = "核对", prompt = "输入" } } }) }
                end
                return "收到"
            end
            child_step = child_step + 1
            if child_step > 1 then return "子最终回答" end
            local calls = host.array()
            for index, name in ipairs(order) do
                calls[index] = { id = "call-" .. index, name = name,
                    arguments = name == "send_message" and { agent = "lead", message = "调查结论" } or {} }
            end
            return { text = "", calls = calls }
        end })
        test.start()
        test.start_child(test.children[1])
        local pending = test.services(function(ctx) return ctx.agent:pending("root") end)
        local notice = pending[#pending].text
        local is_omitted = order[#order] == "send_message"
        assert((notice:find("子最终回答", 1, true) == nil) == is_omitted, table.concat(order, ","))
        assert(not is_omitted or notice:find("结束语已省略", 1, true))
        test.continue()
        assert(test.invoke("wait", { session_id = "root" }).text == "收到")
        test.close()
    end
end

local function closing_notice_states()
    local test = fixture()
    test.start()
    test.start_child(test.children[1])
    test.services(function(ctx)
        for _, state in ipairs({ "succeeded", "failed", "cancelled" }) do
            local message = ctx.session.complete_activation({ session_id = "child-1", root_session_id = "root",
                parent_session_id = "root", parent_turn_id = "root-turn", parent_call_id = "launch",
                name = "worker", run_id = "notice-" .. state },
                { state = state, code = state ~= "succeeded" and "原因" or nil })
            assert(message.text:find(state == "succeeded" and "再发送消息" or "未完成", 1, true))
            assert(state == "succeeded" or message.text:find("原因", 1, true))
        end
    end)
    test.close()
end

local function child_approval_denied()
    local test = fixture({ policy = function(request)
        return request.depth > 0 and "requires_approval" or "allow"
    end })
    test.start()
    local result = test.start_child(test.children[1])
    assert(result.state == "failed" and result.code == "permission_denied")
    assert(#test.inputs == 2)
    for _, frame in ipairs(test.frames) do assert(frame.kind ~= "approval_requested") end
    test.close()
end

local function test_ac_sa_048()
    local blocked = fixture()
    blocked.start()
    blocked.start_child(blocked.children[1])
    blocked.services(function(ctx)
        local event = ctx.session.event
        function ctx.session.event(turn, kind, fields)
            if kind == "step_start" and turn.input_source == "inbox" then error({ code = "step_blocked" }, 0) end
            return event(turn, kind, fields)
        end
    end)
    local failed = blocked.continue()
    assert(failed.state == "failed" and failed.code == "step_blocked")
    local pending = blocked.services(function(ctx) return ctx.agent:pending("root") end)
    assert(#pending == 1)
    blocked.close()

    local dropped = fixture({ response = function(request)
        if request.session_id ~= "root" then return "子结果" end
        for _, message in ipairs(request.messages) do
            if message.source then error({ code = "model_down" }, 0) end
        end
        if #request.messages > 1 then return "父先完成" end
        return { text = "启动子任务", calls = host.array({ { id = "launch", name = "subagent",
            arguments = { description = "提取", prompt = "独立任务", name = "worker" } } }) }
    end })
    dropped.start()
    dropped.start_child(dropped.children[1])
    local settled = dropped.continue()
    assert(settled.state == "failed" and settled.code == "model_down")
    pending = dropped.services(function(ctx) return ctx.agent:pending("root") end)
    assert(#pending == 0)
    dropped.close()
end

local tests = { asynchronous_receipt, early_notification_pairing, limits_and_cleanup, provider_lifecycle,
    native_identity, configured_capacity_and_permission, creation_ceiling_rejects_before_reservation,
    rejected_creation_is_not_continuable, completion_waits_for_cleanup,
    interrupt_preserves_children, pending_creation_cancelled,
    closed_tree_rejects_unstarted_child, underscore_name_starts, test_ac_sa_047, child_approval_denied,
    initial_delivery_guidance, closing_text_follows_last_action, closing_notice_states, test_ac_sa_048 }
for _, test in ipairs(tests) do test() end
print("子代理Lua单测通过：" .. #tests)
