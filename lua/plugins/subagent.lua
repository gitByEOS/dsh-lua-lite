local host = require("bridge.host")
local Fiber = require("cordis.fiber")
local Values = require("cordis.values")
local Permission = require("plugins.permission")

local function fail(code)
    error({ code = code }, 0)
end

local function is_text(value)
    return type(value) == "string" and value:find("%S") ~= nil and utf8.len(value) ~= nil
end

local function with_result_delivery_guidance(prompt)
    return prompt .. "\n\n父代理仍在线时，你的最终回答会自动交付。请在最终回答中包含结果和相关证据；"
        .. "父代理不会收到你的完整会话、工具输出或推理。若最后动作是向直接父代理发送消息，"
        .. "完成通知将省略最终回答，请把结果和相关证据写入那条消息。"
end

local function source_key(session_id, turn_id, call_id)
    return session_id .. "\0" .. turn_id .. "\0" .. call_id
end

local function present(value)
    return value ~= nil and not rawequal(value, host.null)
end

local function validate_model_arguments(arguments)
    local provider, model, effort = arguments.provider, arguments.model, arguments.reasoning_effort
    local has_any = present(provider) or present(model) or present(effort)
    if not has_any then return end
    local has_provider, has_model = present(provider), present(model)
    if has_provider ~= has_model then fail("invalid_subagent_arguments") end
    if present(effort) and (not has_provider or not has_model) then fail("invalid_subagent_arguments") end
    if has_provider and not is_text(provider) then fail("invalid_subagent_arguments") end
    if has_model and not is_text(model) then fail("invalid_subagent_arguments") end
    if present(effort) and not is_text(effort) then fail("invalid_subagent_arguments") end
end

return { inject = { agent = true, session = true }, setup = function(ctx, config)
    config = config or {}
    local maximum = config.max_active_subagents or 8
    assert(type(maximum) == "number" and maximum % 1 == 0 and maximum > 0
        and maximum <= math.maxinteger, "子代理活跃容量必须是正整数")
    assert(config.permission_mode == nil or Permission.is_mode(config.permission_mode), "无效子代理权限模式")
    local providers, listeners, sources, runs, names, closed_sources = {}, {}, {}, {}, {}, {}
    local resident, admissions, pending_jobs, closed_job_notifications = {}, {}, {}, {}
    local is_jobs_closing = false
    local service, message_sequence = {}, 0
    local disposed = {}

    local function publish(name, provider)
        for listener in pairs(listeners) do listener(name, provider) end
    end

    local function check_access(caller)
        if not ctx:shares_scope(caller, "subagent") or caller:get("subagent") ~= service then
            fail("subagent_service_unavailable")
        end
    end

    function service:register_provider(caller, name, provider)
        check_access(caller)
        assert(type(name) == "string" and (type(provider) == "function" or type(provider) == "table"), "无效子代理提供方")
        if providers[name] then fail("subagent_provider_already_registered") end
        local definition = type(provider) == "function" and { start = provider } or provider
        assert(type(definition.start) == "function" or type(definition.prepare_continuable) == "function", "提供方缺少执行能力")
        local entry = { owner = assert(Fiber.of(caller)), start = definition.start,
            prepare_continuable = definition.prepare_continuable }
        return caller:effect(function()
            providers[name] = entry
            publish(name, entry)
            return function()
                if providers[name] ~= entry then return end
                providers[name] = nil
                publish(name, nil)
            end
        end)
    end

    function service:watch_provider(caller, name, listener)
        check_access(caller)
        return caller:effect(function()
            local function changed(changed_name, provider)
                if changed_name == name then listener(provider ~= nil) end
            end
            listeners[changed] = true
            if providers[name] then listener(true) end
            return function() listeners[changed] = nil; listener(false) end
        end)
    end

    function service:reset_closing_text(session_id)
        local activation = resident[session_id]
        if activation then activation.omit_closing_text = false end
    end

    -- 同一驻留期可含多个turn；只有待消息与后续turn均结清才归还容量。
    function service:complete(run_id, result)
        local activation = runs[run_id]
        if not activation or activation.state == "settled" or activation.state == "closing" then return false end
        local agent = ctx.agent:get(activation.session_id)
        local tree = ctx.agent:tree(activation.parent_session_id)
        if activation.mode == "continuable" and activation.state ~= "cancelling" and tree.state == "open"
            and agent and (agent.state ~= "idle" or #agent.inbox > 0
                or (activation.pending_deliveries or 0) > 0) then return false end
        activation.state = "closing"
        local message_result = { state = result.state, code = result.code, text = result.text,
            session_id = result.session_id, turn_id = result.turn_id }
        local identity = Values.copy(activation.identity, 32)
        identity.parent_session_id = activation.parent_session_id
        identity.name, identity.omit_closing_text = activation.name, activation.omit_closing_text
        local message = ctx.session.complete_activation(identity, message_result)
        activation.state, activation.result = "settled", message_result
        if resident[activation.session_id] == activation then resident[activation.session_id] = nil end
        tree.active_subagents = tree.active_subagents - 1
        host.await("turn.agent_notify", { session_id = activation.session_id })
        ctx.agent:enqueue(activation.parent_session_id, message)
        self:retry_job_notifications(activation.root_session_id)
        return true
    end

    local function next_message_id(sender)
        message_sequence = message_sequence + 1
        local clock = host.await("turn.clock")
        return sender.session_id .. ":message:" .. clock.monotonic_ns .. ":" .. message_sequence
    end

    local function message_sender(agent)
        return { session_id = agent.session_id, root_session_id = agent.root_session_id,
            name = agent.depth == 0 and "lead" or ctx.session.descriptor(agent.session_id).name }
    end

    local function queue_message(sender, target, text, is_running)
        local message_id = next_message_id(sender)
        if is_running and not is_running() then fail("turn_cancelled") end
        local notification = ctx.session.queue_message(message_sender(sender), target.session_id, text, message_id)
        ctx.agent:queue(target.session_id, notification)
        return message_id
    end

    function service:provider_mode(name)
        local provider = providers[name]
        return provider and provider.prepare_continuable and "continuable" or "one-shot"
    end

    function service:resolve_name(sender, name)
        if not is_text(name) then fail("invalid_agent_name") end
        if name == "lead" then return sender.root_session_id end
        for _, entry in ipairs(ctx.session.catalog(sender.root_session_id)) do
            if entry.name == name then return entry.child_session_id end
        end
        if name:find("/", 1, true) then fail("agent_name_not_found") end
        return name
    end

    local function validate_sender(sender)
        if not sender or ctx.agent:get(sender.session_id) ~= sender or disposed[sender.session_id] then fail("agent_not_found") end
        local tree = ctx.agent:tree(sender.session_id)
        if tree.state ~= "open" then fail("turn_cancelled") end
        if sender.depth > 0 then
            local activation = resident[sender.session_id]
            if not activation or activation.mode ~= "continuable" or activation.state ~= "running" then
                fail("subagent_not_resumable")
            end
        end
        return tree
    end

    -- 创建 run 已拒绝的目标保留历史，但不能再被当成可继续会话。
    local function creation_rejected(session_id)
        local header = ctx.session.header(session_id)
        if not header or type(header.run_id) ~= "string" then return false end
        for _, event in ipairs(ctx.session.raw_events(session_id)) do
            local run_id = event.run_id or (event.source and event.source.run_id)
            if event.kind == "activation_rejected" and run_id == header.run_id then return true end
        end
        return false
    end

    local function target_descriptor(sender, target_id)
        if disposed[target_id] then fail("agent_not_found") end
        local header, descriptor = ctx.session.header(target_id), ctx.session.descriptor(target_id)
        if not header or header.root_session_id ~= sender.root_session_id then fail("agent_not_found") end
        if header.depth == 0 then return nil end
        if not descriptor or descriptor.mode ~= "continuable" or creation_rejected(target_id) then
            fail("subagent_not_resumable")
        end
        if header.parent_session_id ~= sender.root_session_id then fail("agent_not_found") end
        for _, entry in ipairs(ctx.session.catalog(header.parent_session_id)) do
            if entry.child_session_id == target_id and entry.name == descriptor.name
                and entry.mode == descriptor.mode and entry.provider == descriptor.provider then return descriptor end
        end
        fail("subagent_not_resumable")
    end

    local function check_host_permission(descriptor)
        local options = host.await("turn.host_permission_options")
        if not Permission.allows(descriptor.permission_mode, options.permission_mode) then fail("permission_denied") end
    end

    local function start_existing(sender, target_id, descriptor, deliver, call_id, is_running)
        local tree = validate_sender(sender)
        check_host_permission(descriptor)
        if tree.active_subagents >= maximum then fail("subagent_active_limit") end
        tree.active_subagents = tree.active_subagents + 1
        local is_identified, identity = pcall(host.await, "turn.child_identity", {
            session_id = target_id, call_id = call_id, parent_session_id = sender.session_id })
        if not is_identified or identity.state == "cancelled" or identity.state == "rejected" then
            tree.active_subagents = tree.active_subagents - 1
            if not is_identified then error(identity, 0) end
            fail(identity.code)
        end
        local activation = { name = descriptor.name, mode = "continuable", state = "creating", identity = identity,
            session_id = target_id, run_id = identity.run_id, root_session_id = sender.root_session_id,
            parent_session_id = ctx.session.header(target_id).parent_session_id,
            parent_turn_id = identity.parent_turn_id, call_id = call_id }
        runs[identity.run_id], resident[target_id] = activation, activation
        if tree.state ~= "open" or (is_running and not is_running()) then
            resident[target_id], runs[identity.run_id] = nil, nil
            tree.active_subagents = tree.active_subagents - 1
            fail("turn_cancelled")
        end
        local is_started, receipt = pcall(function()
            ctx.session.begin_activation(identity, descriptor)
            if disposed[target_id] or activation.state ~= "creating" or tree.state ~= "open"
                or (is_running and not is_running()) then fail("turn_cancelled") end
            local target = ctx.agent:register_child(identity)
            ctx.agent:refresh_inbox(target_id)
            local message_id = deliver(target)
            target.state = "scheduled"
            local outcome = host.await("turn.child_start", { identity = identity, is_continuation = true,
                prompt = "", permission_mode = descriptor.permission_mode })
            if outcome.state ~= "accepted" then fail(outcome.code or "turn_cancelled") end
            if activation.state == "creating" then activation.state = "running" end
            return message_id
        end)
        if is_started then return receipt end
        local code = type(receipt) == "table" and receipt.code or "subagent_start_failed"
        if type(code) == "string" and code:match("^storage") then error(receipt, 0) end
        local target = ctx.agent:get(target_id)
        if target and target.state == "scheduled" then target.state = "idle" end
        activation.state = "cancelling"
        service:complete(identity.run_id, { state = "cancelled", code = code })
        error(receipt, 0)
    end

    function service:close_job_notifications(selected)
        if not selected then is_jobs_closing = true; return end
        for session_id in pairs(selected) do closed_job_notifications[session_id] = true end
    end

    function service:notify_job(session_id, notification)
        if is_jobs_closing or closed_job_notifications[session_id] then return false end
        local target = ctx.agent:require_agent(session_id)
        local tree = ctx.agent:tree(session_id)
        if tree.state ~= "open" then return false end
        if target.depth == 0 then ctx.agent:enqueue(session_id, notification); return true end
        local activation = resident[session_id]
        if admissions[session_id] or (activation and activation.state ~= "running") then
            pending_jobs[session_id] = notification
            return false
        end
        if activation then
            activation.pending_deliveries = (activation.pending_deliveries or 0) + 1
            local is_delivered, issue = pcall(function()
                ctx.agent:queue(session_id, notification)
                ctx.agent:refresh_inbox(session_id)
                ctx.agent:schedule(target)
            end)
            activation.pending_deliveries = activation.pending_deliveries - 1
            if not is_delivered then error(issue, 0) end
            return true
        end
        local parent = ctx.agent:require_agent(ctx.session.header(session_id).parent_session_id)
        local descriptor = target_descriptor(parent, session_id)
        if tree.active_subagents >= maximum then pending_jobs[session_id] = notification; return false end
        admissions[session_id] = true
        local is_started, issue = pcall(start_existing, parent, session_id, descriptor,
            function() return notification.source.message_id end, notification.source.message_id, function()
                return not is_jobs_closing and not closed_job_notifications[session_id]
            end)
        admissions[session_id] = nil
        host.await("turn.agent_notify", { session_id = session_id })
        if not is_started then
            pending_jobs[session_id] = notification
            if type(issue) == "table" and issue.code == "subagent_active_limit" then return false end
            error(issue, 0)
        end
        pending_jobs[session_id] = nil
        return true
    end

    function service:retry_job_notifications(root_id)
        if is_jobs_closing then return end
        local selected = {}
        for session_id, notification in pairs(pending_jobs) do
            local agent = ctx.agent:get(session_id)
            if agent and agent.root_session_id == root_id then selected[session_id] = notification end
        end
        for session_id, notification in pairs(selected) do self:notify_job(session_id, notification) end
    end

    function service:send_message(sender, arguments, call_id, is_running)
        validate_sender(sender)
        if type(arguments) ~= "table" or not is_text(arguments.agent) or not is_text(arguments.message) then
            fail("invalid_agent_message")
        end
        for key in pairs(arguments) do if key ~= "agent" and key ~= "message" then fail("invalid_agent_message") end end
        local target_id = self:resolve_name(sender, arguments.agent)
        if target_id == sender.session_id then fail("agent_message_to_self") end
        local descriptor = target_descriptor(sender, target_id)
        if descriptor then check_host_permission(descriptor) end
        local function is_waiting()
            local activation = resident[target_id]
            return admissions[target_id] or (activation and activation.state == "closing")
        end
        while is_waiting() do
            local generation = host.await("turn.agent_generation", { session_id = target_id })
            if is_waiting() then
                host.await("turn.agent_wait", { session_id = target_id, generation = generation })
            end
            validate_sender(sender)
            if is_running and not is_running() then fail("turn_cancelled") end
        end
        admissions[target_id] = true
        local pending_activation = resident[target_id]
        if pending_activation then pending_activation.pending_deliveries = (pending_activation.pending_deliveries or 0) + 1 end
        local is_success, message_id = pcall(function()
            validate_sender(sender)
            if is_running and not is_running() then fail("turn_cancelled") end
            local target, activation = ctx.agent:get(target_id), resident[target_id]
            if descriptor and not activation then
                return start_existing(sender, target_id, descriptor,
                    function(target) return queue_message(sender, target, arguments.message, is_running) end,
                    call_id or next_message_id(sender), is_running)
            end
            if activation and activation.state ~= "running" then fail("agent_message_busy") end
            local accepted = queue_message(sender, target, arguments.message, is_running)
            if sender.depth > 0 and ctx.session.header(sender.session_id).parent_session_id == target_id then
                resident[sender.session_id].omit_closing_text = true
            end
            ctx.agent:schedule(target)
            return accepted
        end)
        admissions[target_id] = nil
        if pending_activation then
            pending_activation.pending_deliveries = pending_activation.pending_deliveries - 1
        end
        host.await("turn.agent_notify", { session_id = target_id })
        if not is_success then
            if pending_activation and pending_activation.state == "running" then
                local target = ctx.agent:get(target_id)
                if target and target.state == "idle" and #target.inbox == 0 then
                    self:complete(pending_activation.run_id, target.latest or { state = "cancelled", code = "turn_cancelled" })
                end
            end
            error(message_id, 0)
        end
        self:retry_job_notifications(sender.root_session_id)
        return { messageId = message_id }
    end

    local function release(activation)
        local tree = ctx.agent:tree(activation.parent_session_id)
        tree.active_subagents = tree.active_subagents - 1
        sources[activation.source], names[activation.root_session_id][activation.name] = nil, nil
    end

    function service:start(provider_name, turn, call)
        local arguments, parent = call.arguments, ctx.agent:require_agent(turn.session_id)
        if not is_text(arguments.description) or not is_text(arguments.prompt) then fail("invalid_subagent_arguments") end
        for key in pairs(arguments) do
            if key ~= "description" and key ~= "prompt" and key ~= "name"
                and key ~= "provider" and key ~= "model" and key ~= "reasoning_effort" then
                fail("invalid_subagent_arguments")
            end
        end
        validate_model_arguments(arguments)
        if arguments.name ~= nil and (not is_text(arguments.name) or #arguments.name > 32
            or arguments.name == "lead" or not arguments.name:match("^[a-z][a-z0-9_-]*$")) then fail("invalid_subagent_name") end
        local tree, provider = ctx.agent:tree(turn.session_id), providers[provider_name]
        if tree.state ~= "open" or turn.state ~= "running"
            or closed_sources[source_key(turn.session_id, turn.turn_id, "")] then fail("turn_cancelled") end
        if parent.depth >= 1 then fail("subagent_depth_limit") end
        if not provider or provider.owner.state ~= "active" then fail("subagent_provider_unavailable") end
        local key = source_key(turn.session_id, turn.turn_id, call.id)
        if sources[key] then fail("subagent_source_already_started") end
        if tree.active_subagents >= maximum then fail("subagent_active_limit") end
        names[parent.root_session_id] = names[parent.root_session_id] or {}
        for _, entry in ipairs(ctx.session.catalog(parent.session_id)) do
            names[parent.root_session_id][entry.name] = names[parent.root_session_id][entry.name] or entry
        end
        local sequence = 1
        while names[parent.root_session_id]["agent-" .. sequence] do sequence = sequence + 1 end
        local name = arguments.name or ("agent-" .. sequence)
        if names[parent.root_session_id][name] then fail("subagent_name_in_use") end
        -- 有效权限不得超过当前父 turn 的宿主上限；超限不得先占名额或写创建事实。
        local ceiling = turn.permission_mode
        if not Permission.is_mode(ceiling) then ceiling = "read-only" end
        local permission_mode = config.permission_mode or ceiling
        if not Permission.allows(permission_mode, ceiling) then
            fail("permission_denied")
        end
        local mode = provider.prepare_continuable and "continuable" or "one-shot"
        if provider.prepare_continuable then provider.prepare_continuable({ parent = parent }) end
        local activation = { name = name, description = arguments.description, prompt = arguments.prompt,
            state = "creating", source = key, mode = mode,
            root_session_id = parent.root_session_id, parent_session_id = turn.session_id,
            parent_turn_id = turn.turn_id, call_id = call.id }
        sources[key], names[parent.root_session_id][name] = activation, activation
        tree.active_subagents = tree.active_subagents + 1
        local is_identified, identity = pcall(host.await, "turn.child_identity", { call_id = call.id })
        if not is_identified then release(activation); error(identity, 0) end
        if identity.state == "cancelled" or identity.state == "rejected" then
            release(activation)
            fail(identity.code or "turn_cancelled")
        end
        activation.identity, activation.session_id, activation.run_id = identity, identity.session_id, identity.run_id
        runs[activation.run_id] = activation
        ctx.session.register_child(identity, { name = name, description = arguments.description,
            prompt = arguments.prompt, permission_mode = permission_mode, mode = mode, provider = provider_name })
        if mode == "continuable" then
            resident[identity.session_id] = activation
            local child = ctx.agent:register_child(identity)
            queue_message(parent, child, with_result_delivery_guidance(arguments.prompt))
            child.state = "scheduled"
        end
        if tree.state ~= "open" or activation.state == "cancelling" or turn.state ~= "running" then
            activation.state = "cancelling"
            local child = ctx.agent:get(identity.session_id)
            if child and child.state == "scheduled" then child.state = "idle" end
            self:complete(activation.run_id, { state = "cancelled", code = "turn_cancelled" })
            fail("turn_cancelled")
        end
        local function launch()
            local request = { identity = identity, prompt = with_result_delivery_guidance(arguments.prompt), permission_mode = permission_mode,
                max_steps = turn.max_steps, max_context = turn.max_context, is_continuation = mode == "continuable" }
            if is_text(arguments.provider) and is_text(arguments.model) then
                request.provider, request.model = arguments.provider, arguments.model
                if is_text(arguments.reasoning_effort) then request.reasoning_effort = arguments.reasoning_effort end
            end
            if mode == "continuable" then return host.await("turn.child_start", request) end
            return provider.start(request)
        end
        local is_started, outcome = pcall(launch)
        if not is_started then
            ctx.session.reject_activation(identity)
            runs[activation.run_id] = nil
            release(activation)
            error(outcome, 0)
        end
        if outcome.state ~= "accepted" then
            if outcome.state == "cancelled" then
                activation.state = "cancelling"
                local child = ctx.agent:get(identity.session_id)
                if child and child.state == "scheduled" then child.state = "idle" end
                self:complete(activation.run_id, { state = "cancelled", code = outcome.code or "turn_cancelled" })
            else
                ctx.session.reject_activation(identity)
                runs[activation.run_id] = nil
                release(activation)
            end
            fail(outcome.code or "turn_cancelled")
        end
        if activation.state == "creating" then activation.state = "running" end
        return { state = "succeeded", value = { kind = "activation", name = name } }
    end

    function service:dispose_owner(session_id)
        disposed[session_id], closed_job_notifications[session_id], pending_jobs[session_id] = true, true, nil
        local activation = resident[session_id]
        if activation and activation.state ~= "settled" then activation.state = "cancelling" end
        while admissions[session_id] do
            local generation = host.await("turn.agent_generation", { session_id = session_id })
            if admissions[session_id] then host.await("turn.agent_wait", { session_id = session_id, generation = generation }) end
        end
        return true
    end

    function service:admit(identity)
        if disposed[identity.session_id] then return false end
        if not identity.run_id or rawequal(identity.run_id, host.null) then return true end
        local activation = runs[identity.run_id]
        return activation ~= nil and activation.session_id == identity.session_id
            and activation.state ~= "settled" and activation.state ~= "cancelling"
            and ctx.agent:tree(activation.parent_session_id).state == "open"
    end

    function service:get(input)
        if type(input.parent_session_id) ~= "string" or type(input.parent_turn_id) ~= "string"
            or type(input.call_id) ~= "string" then fail("invalid_application_input") end
        local activation = sources[source_key(input.parent_session_id, input.parent_turn_id, input.call_id)]
        if not activation then return ctx.session.delegation(input) end
        return { name = activation.name, description = activation.description, prompt = activation.prompt,
            run_id = activation.run_id, child_session_id = activation.session_id,
            child_turn_id = activation.identity.turn_id, root_session_id = activation.root_session_id,
            parent_session_id = activation.parent_session_id, parent_turn_id = activation.parent_turn_id,
            call_id = activation.call_id, state = activation.state, result = Values.copy(activation.result, 64) }
    end

    function service:stop(session_id, turn_id)
        local tree = ctx.agent:tree(session_id)
        local selected, creating_calls = {}, host.array()
        if turn_id ~= nil then closed_sources[source_key(session_id, turn_id, "")] = true end
        if turn_id == nil then
            tree.state = "closing"
            for _, agent in pairs(tree.agents) do
                if agent.state == "scheduled" then agent.state = "idle" end
            end
        end
        local candidates = {}
        for _, activation in pairs(runs) do candidates[activation] = true end
        for _, activation in pairs(sources) do candidates[activation] = true end
        for activation in pairs(candidates) do
            local is_selected = activation.root_session_id == tree.root_session_id
                and (turn_id == nil or (activation.parent_session_id == session_id and activation.parent_turn_id == turn_id))
            if is_selected and activation.state ~= "settled" then
                creating_calls[#creating_calls + 1] = activation.call_id
                activation.state = "cancelling"
                if activation.session_id then selected[#selected + 1] = activation.session_id end
            end
        end
        return selected, creating_calls
    end

    function service:is_settled(session_id)
        return ctx.agent:tree(session_id).active_subagents == 0
    end

    ctx:provide("subagent", service)
end }
