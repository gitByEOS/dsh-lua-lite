local host = require("bridge.host")
local Values = require("cordis.values")
local Trajectory = require("plugins.trajectory")
local Recovery = require("plugins.session_recovery")
local Surface = require("plugins.session_surface")

local function present(value)
    return value ~= nil and not rawequal(value, host.null)
end

local function fail(code) error({ code = code }, 0) end

local function model_messages(messages)
    local result = Values.copy(messages, 60)
    for _, message in ipairs(result) do message._source_seq, message._message_index = nil, nil end
    return result
end

local function same(left, right)
    local is_valid, is_same = pcall(function() return Surface.encode(left) == Surface.encode(right) end)
    return is_valid and is_same
end

local function nodes_of(messages)
    local nodes, seen, current = host.array(), {}, nil
    for _, message in ipairs(messages) do
        local seq = message._source_seq
        if not seq then fail("compaction_log_inconsistent") end
        if not current or current.seq ~= seq then
            if seen[seq] then fail("compaction_log_inconsistent") end
            current, seen[seq] = { seq = seq, messages = host.array() }, true
            nodes[#nodes + 1] = current
        end
        if message._message_index ~= #current.messages + 1 then fail("compaction_log_inconsistent") end
        current.messages[#current.messages + 1] = Values.copy(message, 60)
    end
    return nodes
end

local function ordered_partition(snapshot, fields)
    return same(snapshot.surface_seqs, fields.surface_seqs)
        and same(snapshot.shadowed_seqs, fields.shadowed_seqs)
        and same(snapshot.retained_seqs, fields.retained_seqs)
end

local function snapshot_of(session, turn, input_seq)
    local input = type(input_seq) == "number" and session.events[input_seq]
    if not input or input.seq ~= input_seq or input.kind ~= "model_input" or input.purpose == "compaction"
        or input.turn_id ~= turn.turn_id or input.step ~= turn.step then return nil end
    local request = input._private and input._private.request
    if not request or request.session_id ~= turn.session_id or request.turn_id ~= turn.turn_id
        or type(request.max_context) ~= "number" or not (request.max_context > 0 and request.max_context < math.huge)
        or not same(request.messages, model_messages(session.messages)) then return nil end
    local nodes, retained, latest_input, latest_batch = nodes_of(session.messages), {}, nil, nil
    for _, event in ipairs(session.events) do
        if event.kind == "input" then latest_input = event.seq end
        if event.kind == "message_batch" then latest_batch = event.seq end
        if event.turn_id == turn.turn_id and (event.kind == "input" or event.kind == "inbox") then
            retained[event.seq] = true
        end
    end
    if latest_input then retained[latest_input] = true end
    if latest_batch then retained[latest_batch] = true end
    local result = { nodes = nodes, surface_seqs = host.array(), shadowed_seqs = host.array(), retained_seqs = host.array() }
    for _, node in ipairs(nodes) do
        if node.seq >= input_seq or not session.events[node.seq] then return nil end
        for _, message in ipairs(node.messages) do
            if message.role == "system" or message.role == "developer" then retained[node.seq] = true end
        end
        result.surface_seqs[#result.surface_seqs + 1] = node.seq
        local target = retained[node.seq] and result.retained_seqs or result.shadowed_seqs
        target[#target + 1] = node.seq
    end
    if #result.shadowed_seqs == 0 then return nil end
    local is_material = false
    for _, node in ipairs(nodes) do
        for _, message in ipairs(node.messages) do
            if not retained[node.seq] and ((type(message.text) == "string" and message.text:find("%S"))
                or #(message.images or {}) > 0 or #(message.tool_calls or {}) > 0 or message.result ~= nil) then
                is_material = true
            end
        end
    end
    return is_material and result or nil
end

local function selected_nodes(snapshot, sequences)
    local selected, nodes = {}, host.array()
    for _, seq in ipairs(sequences) do selected[seq] = true end
    for _, node in ipairs(snapshot.nodes) do if selected[node.seq] then nodes[#nodes + 1] = node end end
    return nodes
end

local function replacement(snapshot, text, seq)
    local messages, tail, retained, is_header = host.array(), host.array(), {}, true
    for _, source in ipairs(snapshot.retained_seqs) do retained[source] = true end
    for _, node in ipairs(snapshot.nodes) do
        local is_system = true
        for _, message in ipairs(node.messages) do
            is_system = is_system and (message.role == "system" or message.role == "developer")
        end
        is_header = is_header and is_system
        if retained[node.seq] then
            local target = is_header and messages or tail
            for _, message in ipairs(node.messages) do target[#target + 1] = Values.copy(message, 60) end
        end
    end
    messages[#messages + 1] = { role = "user", text = text, _source_seq = seq, _message_index = 1 }
    for _, message in ipairs(tail) do messages[#messages + 1] = message end
    return messages
end

local function shrink_evidence(snapshot, text, seq)
    local material = Surface.material(selected_nodes(snapshot, snapshot.shadowed_seqs))
    local text_bytes = 0
    for _, unit in ipairs(material) do text_bytes = text_bytes + #unit.text end
    local before = host.array()
    for _, node in ipairs(snapshot.nodes) do
        for _, message in ipairs(node.messages) do before[#before + 1] = message end
    end
    local messages = replacement(snapshot, text, seq)
    local before_bytes, after_bytes = Surface.request_size(before), Surface.request_size(messages)
    return #text < text_bytes and after_bytes < before_bytes, messages, before_bytes, after_bytes
end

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

    local surface_events = { input = true, message_batch = true, assistant = true, inbox = true }

    local function append_message(session, event, message, index)
        message = Values.copy(message, 60)
        message._source_seq, message._message_index = event.seq, index
        session.messages[#session.messages + 1] = message
    end

    local function apply_compaction(session, event)
        local lock = session.compaction
        if lock and ((lock.summary and not lock.replace and event.kind ~= "compaction/replace")
            or (lock.replace and event.kind ~= "compaction/end")) then fail("compaction_log_inconsistent") end
        if event.kind == "compaction/start" then
            if lock then fail("compaction_log_inconsistent") end
            for _, previous in ipairs(session.events) do
                if previous.kind == "compaction/start" and previous.compaction_id == event.compaction_id then
                    fail("compaction_log_inconsistent")
                end
            end
            local snapshot = snapshot_of(session, event, event.model_input_seq)
            if type(event.compaction_id) ~= "string" or event.compaction_id == "" or not snapshot
                or not ordered_partition(snapshot, event) then fail("compaction_log_inconsistent") end
            session.compaction = { start = event }
            return
        end
        if not lock or event.compaction_id ~= lock.start.compaction_id or event.turn_id ~= lock.start.turn_id
            or event.step ~= lock.start.step then fail("compaction_log_inconsistent") end
        if event.kind == "compaction/summary" then
            if lock.summary or lock.replace or not Surface.is_checkpoint(event.text)
                or not same(event.shadowed_seqs, lock.start.shadowed_seqs) then
                fail("compaction_log_inconsistent")
            end
            lock.summary = event
        elseif event.kind == "compaction/replace" then
            local summary = lock.summary
            if not summary or lock.replace or event.summary_seq ~= summary.seq or event.seq ~= summary.seq + 1
                or not same(event.shadowed_seqs, lock.start.shadowed_seqs)
                or not same(event.retained_seqs, lock.start.retained_seqs) then fail("compaction_log_inconsistent") end
            local snapshot = snapshot_of(session, event, lock.start.model_input_seq)
            if not snapshot or not ordered_partition(snapshot, lock.start) then fail("compaction_log_inconsistent") end
            local is_shorter, _, before, after = shrink_evidence(snapshot, summary.text, event.seq)
            if not is_shorter or event.before_bytes ~= before or event.after_bytes ~= after then
                fail("compaction_log_inconsistent")
            end
            lock.replace = event
        elseif event.kind == "compaction/end" then
            if event.state == "succeeded" then
                if not lock.replace or event.seq ~= lock.replace.seq + 1 then fail("compaction_log_inconsistent") end
                local snapshot = snapshot_of(session, event, lock.start.model_input_seq)
                if not snapshot then fail("compaction_log_inconsistent") end
                session.messages = replacement(snapshot, lock.summary.text, lock.replace.seq)
            elseif lock.summary or lock.replace or (event.state ~= "failed" and event.state ~= "cancelled"
                and event.state ~= "interrupted") then fail("compaction_log_inconsistent") end
            session.compaction = nil
        else
            fail("compaction_log_inconsistent")
        end
    end

    -- 消息和待输入均从已提交事实派生，不保存第二份权威状态。
    local function apply(event)
        local session = assert(sessions[event.session_id], "会话身份未登记")
        if event.seq ~= session.seq + 1 then fail("compaction_log_inconsistent") end
        if session.compaction and (surface_events[event.kind] or event.kind == "terminal") then
            fail("compaction_log_inconsistent")
        end
        local lock = session.compaction
        if lock and (lock.summary or lock.replace) and not event.kind:match("^compaction/") then
            fail("compaction_log_inconsistent")
        end
        if event.kind:match("^compaction/") then apply_compaction(session, event) end
        session.events[#session.events + 1], session.seq = event, event.seq
        if present(event.turn_id) then
            local turn = turn_of(session, event)
            turn.events[#turn.events + 1] = event
            if event.kind == "terminal" then turn.state = event.state end
        end
        local private = event._private
        if event.kind == "input" then
            append_message(session, event, { role = "user", text = event.text, images = private and private.images }, 1)
        elseif event.kind == "message_batch" then
            for index, message in ipairs(private.messages) do append_message(session, event, message, index) end
        elseif event.kind == "assistant" then
            append_message(session, event, { role = "assistant", text = event.text }, 1)
        elseif event.kind == "inbox_pending" then
            session.pending[event.source.run_id] = { text = event.text, source = event.source }
        elseif event.kind == "inbox_claimed" then
            for _, run_id in ipairs(event.run_ids) do session.pending[run_id] = nil end
        elseif event.kind == "inbox" then
            append_message(session, event, { role = "user", text = event.text, source = event.source }, 1)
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
        for _, event in ipairs(events) do
            local issue = sessions[event.session_id].write_issue
            if issue then error(issue, 0) end
        end
        for _, event in ipairs(events) do
            local session = sessions[event.session_id]
            if (session.compaction or session.compaction_reservation) and (surface_events[event.kind]
                or event.kind == "terminal") then fail("compaction_busy") end
        end
        local summaries = {}
        for _, event in ipairs(events) do
            local session = sessions[event.session_id]
            session.write_seq = (session.write_seq or session.seq) + 1
            event.seq = session.write_seq
            if event.kind == "compaction/summary" then summaries[event.compaction_id] = event.seq end
            if event.kind == "compaction/replace" then event.summary_seq = summaries[event.compaction_id] end
        end
        local is_stored, stored = pcall(append, events)
        if not is_stored then
            for _, event in ipairs(events) do sessions[event.session_id].write_issue = stored end
            error(stored, 0)
        end
        local ready = {}
        for _, event in ipairs(stored) do
            local session = sessions[event.session_id]
            session.committed = session.committed or {}
            if event.seq > session.seq then session.committed[event.seq] = event end
            ready[event.session_id] = session
        end
        local pending = {}
        for _, session in pairs(ready) do
            local seq = session.seq + 1
            while session.committed[seq] do
                pending[#pending + 1] = session.committed[seq]
                seq = seq + 1
            end
        end
        table.sort(pending, function(left, right) return left.event_id < right.event_id end)
        local notifications = {}
        for _, event in ipairs(pending) do
            local session = sessions[event.session_id]
            if event.seq == session.seq + 1 then
                session.committed[event.seq] = nil
                apply(event)
                if storage_facts[event.kind] then notifications[#notifications + 1] = public(event) end
            end
        end
        for _, event in ipairs(notifications) do host.await("turn.storage_frame", event) end
        for _, session in pairs(ready) do
            local waiter = session.compaction_waiter
            if waiter and session.seq >= waiter.seq then
                session.compaction_waiter = nil
                host.await("turn.signal", { turn_id = waiter.turn_id, is_interrupt = false })
            end
        end
        return stored
    end

    local function await_applied(session, turn, seq)
        if session.seq >= seq then return end
        session.compaction_waiter = { turn_id = turn.turn_id, seq = seq }
        while session.seq < seq do
            host.await("turn.wait")
            if session.write_issue then error(session.write_issue, 0) end
        end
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
        local session = sessions[turn.session_id]
        if session.write_issue then error(session.write_issue, 0) end
        if session.compaction and (surface_events[kind] or kind == "terminal") then fail("compaction_busy") end
        if kind == "compaction/start" then
            if session.compaction or session.compaction_reservation then fail("compaction_busy") end
            local snapshot = snapshot_of(session, turn, fields.model_input_seq)
            if not snapshot or not ordered_partition(snapshot, fields) then fail("compaction_snapshot_changed") end
            if type(fields.compaction_id) ~= "string" or fields.compaction_id == "" then fail("compaction_invalid_draft") end
            for _, previous in ipairs(session.events) do
                if previous.kind == "compaction/start" and previous.compaction_id == fields.compaction_id then
                    fail("compaction_invalid_draft")
                end
            end
            session.compaction_reservation = fields.compaction_id
        elseif kind == "compaction/end" then
            local lock = session.compaction
            if not lock or lock.start.compaction_id ~= fields.compaction_id or lock.start.turn_id ~= turn.turn_id
                or lock.start.step ~= turn.step or (fields.state ~= "failed" and fields.state ~= "cancelled"
                    and fields.state ~= "interrupted") then fail("compaction_invalid_draft") end
        elseif kind:match("^compaction/") then fail("compaction_invalid_draft") end
        local event = public(commit({ envelope(turn, kind, fields) })[1])
        if kind == "compaction/start" then
            await_applied(session, turn, event.seq)
            session.compaction_reservation = nil
        end
        return event
    end

    function service.compaction_snapshot(turn, input_seq)
        local session = sessions[turn.session_id]
        if session and session.write_issue then error(session.write_issue, 0) end
        if not session or session.compaction or session.compaction_reservation then return nil end
        return snapshot_of(session, turn, input_seq)
    end

    function service.commit_compaction(turn, draft)
        local session = sessions[turn.session_id]
        if session and session.write_issue then error(session.write_issue, 0) end
        if type(draft) ~= "table" then fail("compaction_invalid_draft") end
        if turn.state == "cancelling" then fail("turn_cancelled") end
        local lock = session and session.compaction
        if not lock or lock.start.compaction_id ~= draft.compaction_id or lock.start.turn_id ~= turn.turn_id
            or lock.start.step ~= turn.step or draft.model_input_seq ~= lock.start.model_input_seq then
            fail("compaction_invalid_draft")
        end
        local snapshot = snapshot_of(session, turn, draft.model_input_seq)
        if not snapshot or not ordered_partition(snapshot, draft) or not ordered_partition(snapshot, lock.start) then
            fail("compaction_snapshot_changed")
        end
        if not Surface.is_checkpoint(draft.text) then fail("compaction_invalid_draft") end
        local is_shorter, _, before, after = shrink_evidence(snapshot, draft.text, session.seq + 2)
        if not is_shorter then return nil end
        local events = {
            envelope(turn, "compaction/summary", { compaction_id = draft.compaction_id, text = draft.text,
                shadowed_seqs = Values.copy(draft.shadowed_seqs, 8) }),
            envelope(turn, "compaction/replace", { compaction_id = draft.compaction_id, summary_seq = session.seq + 1,
                shadowed_seqs = Values.copy(draft.shadowed_seqs, 8), retained_seqs = Values.copy(draft.retained_seqs, 8),
                before_bytes = before, after_bytes = after }),
            envelope(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "succeeded", code = host.null }),
        }
        if turn.state == "cancelling" then fail("turn_cancelled") end
        local result = host.array()
        for index, event in ipairs(commit(events)) do result[index] = public(event) end
        await_applied(session, turn, result[#result].seq)
        return result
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
        if session.write_issue then error(session.write_issue, 0) end
        if session.active or session.compaction or session.compaction_reservation then fail("session_busy") end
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
        local issue = sessions[turn.session_id].write_issue
        if issue then error(issue, 0) end
        return { messages = model_messages(sessions[turn.session_id].messages),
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
        local is_repaired, issue = pcall(function()
            for _, event in ipairs(restored_events) do apply(event) end
            Recovery.repair(service, tree.headers)
        end)
        restoring[session_id] = nil
        if not is_repaired then
            for _, header in ipairs(tree.headers) do sessions[header.session_id] = nil end
            error(issue, 0)
        end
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
        return { session_id = session_id, messages = Surface.public_messages(session.messages), events = events, turns = turns }
    end

    service.project = Trajectory.project
    ctx:provide("session", service)
end }
