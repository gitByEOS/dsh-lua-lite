local host = require("bridge.host")
local Fiber = require("cordis.fiber")
local Values = require("cordis.values")

local function fail(code)
    error({ code = code }, 0)
end

local function is_text(value)
    return type(value) == "string" and value:find("%S") ~= nil and utf8.len(value) ~= nil
end

local function source_key(session_id, turn_id, call_id)
    return session_id .. "\0" .. turn_id .. "\0" .. call_id
end

return { inject = { agent = true, session = true }, setup = function(ctx, config)
    config = config or {}
    local maximum = config.max_active_subagents or 8
    assert(type(maximum) == "number" and maximum % 1 == 0 and maximum > 0
        and maximum <= math.maxinteger, "子代理活跃容量必须是正整数")
    assert(config.permission_mode == nil or config.permission_mode == "read-only"
        or config.permission_mode == "workspace-write", "无效子代理权限模式")
    local providers, listeners, sources, runs, names, closed_sources = {}, {}, {}, {}, {}, {}
    local service, sequence = {}, 0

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
        assert(type(provider) == "function" and type(name) == "string", "无效子代理提供方")
        if providers[name] then fail("subagent_provider_already_registered") end
        local entry = { owner = assert(Fiber.of(caller)), start = provider }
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

    local function notification(activation)
        local result = activation.result
        return { text = "子代理「" .. activation.name .. "」已结束（" .. result.state .. "）\n"
                .. (type(result.text) == "string" and result.text or (type(result.code) == "string" and result.code or "")),
            source = { kind = "subagent", child_session_id = activation.session_id, run_id = activation.run_id,
                parent_session_id = activation.parent_session_id, parent_turn_id = activation.parent_turn_id,
                call_id = activation.call_id, name = activation.name, state = result.state, code = result.code } }
    end

    -- 最终清理完成才归还容量；通知入箱与唤醒不复用原工具回执
    function service:complete(run_id, result)
        local activation = runs[run_id]
        if not activation or activation.state == "settled" then return false end
        local message_result = { state = result.state, code = result.code, text = result.text,
            session_id = result.session_id, turn_id = result.turn_id }
        activation.state, activation.result = "settled", message_result
        local tree = ctx.agent:tree(activation.parent_session_id)
        tree.active_subagents = tree.active_subagents - 1
        local message = notification(activation)
        ctx.agent:enqueue(activation.parent_session_id, message)
        return true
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
            if key ~= "description" and key ~= "prompt" and key ~= "name" then fail("invalid_subagent_arguments") end
        end
        if arguments.name ~= nil and (not is_text(arguments.name) or #arguments.name > 32
            or arguments.name == "lead" or not arguments.name:match("^[a-z][a-z0-9-]*$")) then fail("invalid_subagent_name") end
        local tree, provider = ctx.agent:tree(turn.session_id), providers[provider_name]
        if tree.state ~= "open" or turn.state ~= "running"
            or closed_sources[source_key(turn.session_id, turn.turn_id, "")] then fail("turn_cancelled") end
        if parent.depth >= 1 then fail("subagent_depth_limit") end
        if not provider or provider.owner.state ~= "active" then fail("subagent_provider_unavailable") end
        local key = source_key(turn.session_id, turn.turn_id, call.id)
        if sources[key] then fail("subagent_source_already_started") end
        if tree.active_subagents >= maximum then fail("subagent_active_limit") end
        sequence = sequence + 1
        local name = arguments.name or ("agent-" .. sequence)
        names[parent.root_session_id] = names[parent.root_session_id] or {}
        if names[parent.root_session_id][name] then fail("subagent_name_in_use") end
        local activation = { name = name, description = arguments.description, prompt = arguments.prompt,
            state = "creating", source = key,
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
        if tree.state ~= "open" or activation.state == "cancelling" or turn.state ~= "running" then
            self:complete(activation.run_id, { state = "cancelled", code = "turn_cancelled" })
            fail("turn_cancelled")
        end
        local is_started, outcome = pcall(provider.start, { identity = identity, prompt = arguments.prompt,
            permission_mode = config.permission_mode, max_steps = turn.max_steps, max_context = turn.max_context })
        if not is_started then
            runs[activation.run_id] = nil
            release(activation)
            error(outcome, 0)
        end
        if outcome.state ~= "accepted" then
            if outcome.state == "cancelled" then
                self:complete(activation.run_id, { state = "cancelled", code = outcome.code or "turn_cancelled" })
            else
                runs[activation.run_id] = nil
                release(activation)
            end
            fail(outcome.code or "turn_cancelled")
        end
        if activation.state == "creating" then activation.state = "running" end
        return { state = "succeeded", value = { kind = "activation", name = name } }
    end

    function service:admit(identity)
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
        if not activation then return host.null end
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
        for _, activation in pairs(sources) do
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
