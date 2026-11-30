local host = require("bridge.host")
local Values = require("cordis.values")
local Trajectory = require("plugins.trajectory")
local Recovery = require("plugins.session_recovery")

local function present(value)
    return value ~= nil and not rawequal(value, host.null)
end

local function fail(code) error({ code = code }, 0) end

return { inject = { session_persistence = true }, setup = function(ctx)
    local sessions, service = {}, {}

    local function new_session(header)
        local session = { header = header, messages = host.array(), turns = {}, events = {}, seq = 0, pending = {} }
        sessions[header.session_id] = session
        return session
    end

    local function turn_of(session, event)
        for _, turn in ipairs(session.turns) do
            if turn.turn_id == event.turn_id then return turn end
        end
        local turn = { session_id = event.session_id, root_session_id = event.root_session_id,
            turn_id = event.turn_id, events = {}, state = "running", depth = session.header.depth,
            run_id = session.header.run_id }
        session.turns[#session.turns + 1] = turn
        return turn
    end

    -- 消息和待输入均从已提交事实派生，不保存第二份权威状态。
    local function apply(event)
        local session = assert(sessions[event.session_id], "会话身份未登记")
        session.events[#session.events + 1], session.seq = event, event.seq
        if present(event.turn_id) then
            local turn = turn_of(session, event)
            turn.events[#turn.events + 1] = event
            if event.kind == "terminal" then turn.state = event.state end
        end
        local private = event._private
        if event.kind == "input" then
            session.messages[#session.messages + 1] = { role = "user", text = event.text,
                images = private and private.images }
        elseif event.kind == "message_batch" then
            for _, message in ipairs(private.messages) do session.messages[#session.messages + 1] = message end
        elseif event.kind == "assistant" then
            session.messages[#session.messages + 1] = { role = "assistant", text = event.text }
        elseif event.kind == "inbox_pending" then
            session.pending[event.source.run_id] = { text = event.text, source = event.source }
        elseif event.kind == "inbox_claimed" then
            for _, run_id in ipairs(event.run_ids) do session.pending[run_id] = nil end
        elseif event.kind == "inbox" then
            session.messages[#session.messages + 1] = { role = "user", text = event.text, source = event.source }
        end
    end

    local function public(event)
        local result = Values.copy(event, 64)
        result._private, result.event_key = nil, nil
        return result
    end

    local storage_facts = { activation_created = true, activation_finished = true,
        activation_rejected = true, inbox_pending = true, inbox_claimed = true }

    local function append(events)
        local session_id = events[1].session_id
        for _, event in ipairs(events) do
            if event.session_id ~= session_id then
                local stored = ctx.session_persistence:append_batch(host.array(events))
                ctx.session_persistence:flush()
                return stored
            end
        end
        local handle = sessions[session_id].handle
        local stored = handle:append(host.array(events))
        handle:flush()
        return stored
    end

    local function commit(events)
        if #events == 0 then return host.array() end
        local stored = append(events)
        for _, event in ipairs(stored) do
            local session = sessions[event.session_id]
            if event.seq > session.seq then
                apply(event)
                if storage_facts[event.kind] then host.await("turn.storage_frame", public(event)) end
            end
        end
        return stored
    end

    local function envelope(turn, kind, fields)
        local clock = host.await("turn.clock")
        if turn.clock_origin == nil then turn.clock_origin = clock.monotonic_ns end
        fields.kind, fields.time = kind, clock.time
        fields.elapsed_ms = (clock.monotonic_ns - turn.clock_origin) // 1000000
        fields.session_id, fields.turn_id = turn.session_id, turn.turn_id or host.null
        fields.root_session_id, fields.step = turn.root_session_id, fields.step or turn.step
        if kind == "tool_result" then fields.event_key = "tool:" .. turn.turn_id .. ":" .. fields.call_id end
        if kind == "terminal" then fields.event_key = "terminal:" .. turn.turn_id end
        return fields
    end

    function service.event(turn, kind, fields)
        local event = envelope(turn, kind, fields)
        return public(commit({ event })[1])
    end

    function service.timing(turn, measured)
        if not present(measured) then return nil end
        local result = { start_ms = (measured.start_ns - turn.clock_origin) // 1000000 }
        if measured.first_text_ns then result.first_text_ms = (measured.first_text_ns - measured.start_ns) // 1000000 end
        if measured.end_ns then result.duration_ms = (measured.end_ns - measured.start_ns) // 1000000 end
        return result
    end

    function service.register(header)
        if sessions[header.session_id] then return sessions[header.session_id] end
        local handle = ctx.session_persistence:create(header)
        local session = new_session(handle.header)
        session.handle = handle
        return session
    end

    function service.register_child(identity, details)
        local header = Values.copy(identity, 32)
        header.turn_id, header.root_turn_id = nil, nil
        header.child_turn_id, header.name = identity.turn_id, details.name
        header.description, header.prompt = details.description, details.prompt
        header.permission_mode = details.permission_mode
        service.register(header)
        local turn = { session_id = identity.session_id, root_session_id = identity.root_session_id,
            turn_id = host.null }
        service.event(turn, "activation_created", { event_key = "created:" .. identity.run_id,
            source = { run_id = identity.run_id, parent_session_id = identity.parent_session_id,
                parent_turn_id = identity.parent_turn_id, call_id = identity.parent_call_id,
                child_session_id = identity.session_id, name = details.name } })
    end

    function service.admit(input, identity)
        local session_id = present(input.session_id) and input.session_id or identity.session_id
        local session = sessions[session_id]
        if not session then
            if present(input.session_id) then fail("session_not_found") end
            local header = Values.copy(identity, 32)
            header.turn_id, header.root_turn_id = nil, nil
            header.root_session_id = present(identity.root_session_id) and identity.root_session_id or session_id
            session = service.register(header)
        end
        if session.active then fail("session_busy") end
        local turn = { session_id = session_id, root_session_id = session.header.root_session_id,
            turn_id = identity.turn_id, events = {}, state = "running", depth = identity.depth or 0,
            run_id = identity.run_id, permission_mode = identity.permission_mode }
        session.active = turn
        session.turns[#session.turns + 1] = turn
        return turn
    end

    function service.begin(turn, input, project_id, is_continuation)
        local events = { envelope(turn, "accepted", { project_id = project_id }) }
        if not is_continuation then
            local images = input.images and host.array() or nil
            for index, image in ipairs(input.images or {}) do
                images[index] = { media_type = image.media_type, size_bytes = image.size_bytes, sha256 = image.sha256 }
            end
            events[#events + 1] = envelope(turn, "input", { text = input.prompt, images = images,
                _private = { images = input.images } })
        end
        local stored = commit(events)
        local published = host.array()
        for index, event in ipairs(stored) do published[index] = public(event) end
        return published
    end

    function service.abort_admission(turn)
        local session = sessions[turn.session_id]
        session.active = nil
        for index, item in ipairs(session.turns) do
            if item == turn then table.remove(session.turns, index); break end
        end
    end

    function service.model_input(turn)
        return { messages = Values.copy(sessions[turn.session_id].messages, 60),
            session_id = turn.session_id, turn_id = turn.turn_id }
    end

    function service.tool_exchange(turn, text, calls, results, provider_items, images)
        local advertised, messages = host.array(), host.array()
        for index, call in ipairs(calls) do
            advertised[index] = { id = call.id, name = call.name, raw = call.raw or "{}" }
        end
        messages[1] = { role = "assistant", text = text, tool_calls = advertised, provider_items = provider_items }
        for index, call in ipairs(calls) do
            messages[#messages + 1] = { role = "tool", tool_call_id = call.id, result = results[index], images = images[index] }
        end
        return service.event(turn, "message_batch", { _private = { messages = messages } })
    end

    function service.finish(turn, state, code, text)
        local candidates = {}
        if state == "succeeded" then candidates[#candidates + 1] = envelope(turn, "assistant", { text = text }) end
        candidates[#candidates + 1] = envelope(turn, "terminal", { state = state, code = code or host.null })
        local stored = commit(candidates)
        turn.state, sessions[turn.session_id].active = state, nil
        return public(stored[#stored]), #stored == 2 and public(stored[1]) or nil
    end

    function service.complete_activation(header, result)
        local source = { kind = "subagent", child_session_id = header.session_id, run_id = header.run_id,
            parent_session_id = header.parent_session_id, parent_turn_id = header.parent_turn_id,
            call_id = header.parent_call_id, name = header.name, state = result.state, code = result.code }
        local text = "子代理「" .. header.name .. "」已结束（" .. result.state .. "）\n"
            .. (present(result.text) and result.text or (present(result.code) and result.code or ""))
        local child = { session_id = header.session_id, root_session_id = header.root_session_id, turn_id = host.null }
        local parent = { session_id = header.parent_session_id, root_session_id = header.root_session_id, turn_id = host.null }
        commit({
            envelope(child, "activation_finished", { event_key = "finished:" .. header.run_id, result = result, source = source }),
            envelope(parent, "inbox_pending", { event_key = "pending:" .. header.run_id .. ":" .. header.parent_session_id,
                text = text, source = source }),
        })
        return { text = text, source = source }
    end

    function service.inbox(turn, notification)
        local fields = { text = notification.text, source = notification.source }
        local stored = commit({
            envelope(turn, "inbox_claimed", { run_ids = host.array({ notification.source.run_id }) }),
            envelope(turn, "subagent_completed", Values.copy(fields, 32)),
            envelope(turn, "inbox", fields),
        })
        return public(stored[2]), public(stored[3])
    end

    function service.pending(session_id)
        local entries = host.array()
        for _, notification in pairs(sessions[session_id].pending) do entries[#entries + 1] = notification end
        table.sort(entries, function(left, right) return left.source.run_id < right.source.run_id end)
        return entries
    end

    function service.header(session_id) return sessions[session_id] and sessions[session_id].header end
    function service.reject_activation(identity)
        local turn = { session_id = identity.session_id, root_session_id = identity.root_session_id, turn_id = host.null }
        service.event(turn, "activation_rejected", { run_id = identity.run_id,
            event_key = "rejected:" .. identity.run_id })
    end

    function service.delegation(input)
        for _, session in pairs(sessions) do
            local header = session.header
            if header.parent_session_id == input.parent_session_id and header.parent_turn_id == input.parent_turn_id
                and header.parent_call_id == input.call_id then
                local result
                for _, event in ipairs(session.events) do
                    if event.kind == "activation_rejected" then return host.null end
                    if event.kind == "activation_finished" then result = event.result end
                end
                return { name = header.name, description = header.description, prompt = header.prompt,
                    run_id = header.run_id, child_session_id = header.session_id, child_turn_id = header.child_turn_id,
                    root_session_id = header.root_session_id, parent_session_id = header.parent_session_id,
                    parent_turn_id = header.parent_turn_id, call_id = header.parent_call_id,
                    state = result and "settled" or "creating", result = result }
            end
        end
        return host.null
    end
    function service.raw_events(session_id) return sessions[session_id].events end

    local restoring = {}
    function service.restore(session_id)
        if restoring[session_id] then fail("session_busy") end
        if sessions[session_id] then return nil end
        restoring[session_id] = true
        local is_loaded, tree = pcall(ctx.session_persistence.load_tree, ctx.session_persistence, session_id)
        if not is_loaded then restoring[session_id] = nil; error(tree, 0) end
        for _, header in ipairs(tree.headers) do
            local handle = ctx.session_persistence:open(header.session_id, "write")
            local session = new_session(handle.header)
            session.handle = handle
        end
        local restored_events = {}
        for _, header in ipairs(tree.headers) do
            local page = sessions[header.session_id].handle:read(0)
            for _, event in ipairs(page.events) do restored_events[#restored_events + 1] = event end
        end
        table.sort(restored_events, function(left, right) return left.event_id < right.event_id end)
        for _, event in ipairs(restored_events) do apply(event) end
        local is_repaired, issue = pcall(Recovery.repair, service, tree.headers)
        restoring[session_id] = nil
        if not is_repaired then error(issue, 0) end
        return tree.headers
    end

    function service.history(session_id)
        local session = sessions[session_id]
        if not session then fail("session_not_found") end
        local events, turns = host.array(), host.array()
        for _, event in ipairs(session.events) do
            events[#events + 1] = public(event)
        end
        for _, turn in ipairs(session.turns) do
            turns[#turns + 1] = { turn_id = turn.turn_id, state = turn.state, trace = Trajectory.project(turn.events) }
        end
        return { session_id = session_id, messages = session.messages, events = events, turns = turns }
    end

    service.project = Trajectory.project
    ctx:provide("session", service)
end }
