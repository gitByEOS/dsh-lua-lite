local host = require("bridge.host")
local Values = require("cordis.values")
local Trajectory = require("plugins.trajectory")

return { setup = function(ctx)
    local sessions, sequence = {}, 0

    local function event(turn, kind, fields)
        local clock = host.await("turn.clock")
        if turn.clock_origin == nil then turn.clock_origin = clock.monotonic_ns end
        local session = sessions[turn.session_id]
        sequence, session.seq = sequence + 1, session.seq + 1
        fields.kind, fields.event_id, fields.seq = kind, sequence, session.seq
        fields.time = clock.time
        fields.elapsed_ms = (clock.monotonic_ns - turn.clock_origin) // 1000000
        fields.session_id, fields.turn_id = turn.session_id, turn.turn_id
        fields.step = fields.step or turn.step
        turn.events[#turn.events + 1] = fields
        return fields
    end

    local function timing(turn, measured)
        if measured == nil or rawequal(measured, host.null) then return nil end
        local result = { start_ms = (measured.start_ns - turn.clock_origin) // 1000000 }
        if measured.first_text_ns ~= nil then result.first_text_ms = (measured.first_text_ns - measured.start_ns) // 1000000 end
        if measured.end_ns ~= nil then result.duration_ms = (measured.end_ns - measured.start_ns) // 1000000 end
        return result
    end

    local function admit(input, identity)
        local session_id = input.session_id
        if session_id == host.null or session_id == nil then
            session_id = identity.session_id
            sessions[session_id] = { messages = host.array(), turns = {}, seq = 0 }
        end
        local session = sessions[session_id]
        if not session then error({ code = "session_not_found" }, 0) end
        if session.active then error({ code = "session_busy" }, 0) end
        local turn = { session_id = session_id, turn_id = identity.turn_id, events = {}, state = "running" }
        session.active = turn
        session.turns[#session.turns + 1] = turn
        session.messages[#session.messages + 1] = { role = "user", text = input.prompt, images = input.images }
        return turn
    end

    local function model_input(turn)
        local messages = Values.copy(sessions[turn.session_id].messages, 60)
        return { messages = messages, session_id = turn.session_id, turn_id = turn.turn_id }
    end

    local function tool_exchange(turn, text, calls, results, provider_items, images)
        local messages, advertised = sessions[turn.session_id].messages, host.array()
        for index, call in ipairs(calls) do
            advertised[index] = { id = call.id, name = call.name, raw = call.raw or "{}" }
        end
        messages[#messages + 1] = { role = "assistant", text = text, tool_calls = advertised, provider_items = provider_items }
        for index, call in ipairs(calls) do
            messages[#messages + 1] = { role = "tool", tool_call_id = call.id, result = results[index], images = images[index] }
        end
    end

    local function finish(turn, state, code, text)
        local session = sessions[turn.session_id]
        local assistant
        if state == "succeeded" then
            session.messages[#session.messages + 1] = { role = "assistant", text = text }
            assistant = event(turn, "assistant", { text = text })
        end
        local terminal = event(turn, "terminal", { state = state, code = code or host.null })
        turn.state, session.active = state, nil
        return terminal, assistant
    end

    ctx:provide("session", { admit = admit, event = event, model_input = model_input,
        tool_exchange = tool_exchange, finish = finish, timing = timing, project = Trajectory.project })
end }
