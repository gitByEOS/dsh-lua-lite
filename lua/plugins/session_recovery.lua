local host = require("bridge.host")

local Recovery = {}

local function interrupted_batches(events, turn_id)
    local batches, current = {}, nil
    for _, event in ipairs(events) do
        if event.turn_id == turn_id then
            local response = event.kind == "model_output" and event._private and event._private.response
            if type(response) == "table" and response.calls then
                current = { response = response, step = event.step, results = {}, images = {}, started = {}, is_exchanged = false }
                batches[#batches + 1] = current
            end
            if current and event.kind == "tool_started" then current.started[event.call_id] = true end
            if current and event.kind == "tool_result" then
                current.results[event.call_id] = event.result
                current.images[event.call_id] = event._private and event._private.images
            end
            if current and event.kind == "message_batch" then current.is_exchanged = true end
        end
    end
    return batches
end

local function complete_batch(session, turn, batch)
    if batch.is_exchanged then return end
    local results, images = {}, {}
    turn.step = batch.step
    for index, call in ipairs(batch.response.calls) do
        local result = batch.results[call.id]
        if not result then
            local code = batch.started[call.id] and "tool_outcome_unknown" or "tool_not_started"
            result = { state = "failed", code = code }
            session.event(turn, "tool_result", { call_id = call.id, name = call.name, result = result, recovered = true })
        end
        results[index], images[index] = result, batch.images[call.id]
    end
    session.tool_exchange(turn, batch.response.text, batch.response.calls, results, batch.response.provider_items, images)
end

local function close_turns(session, header)
    local open = {}
    for _, event in ipairs(session.raw_events(header.session_id)) do
        if event.kind == "accepted" then open[event.turn_id] = event end
        if event.kind == "terminal" then open[event.turn_id] = nil end
    end
    for turn_id, accepted in pairs(open) do
        local turn = { session_id = header.session_id, root_session_id = header.root_session_id,
            turn_id = turn_id, step = accepted.step, events = {}, state = "running" }
        local batches = interrupted_batches(session.raw_events(header.session_id), turn_id)
        for _, batch in ipairs(batches) do complete_batch(session, turn, batch) end
        session.event(turn, "step_end", { state = "cancelled", code = "turn_interrupted", recovered = true })
        session.finish(turn, "cancelled", "turn_interrupted")
    end
end

local function activation_result(session, header)
    local result
    for _, event in ipairs(session.raw_events(header.session_id)) do
        if event.kind == "activation_finished" or event.kind == "activation_rejected" then return nil end
        if event.kind == "terminal" then
            result = { state = event.state, code = event.code, session_id = header.session_id, turn_id = event.turn_id }
        end
    end
    local text
    for _, message in ipairs(session.history(header.session_id).messages) do
        if message.role == "assistant" then text = message.text end
    end
    return { state = result and result.state or "cancelled", code = result and result.code or "turn_interrupted",
        text = text or host.null, session_id = header.session_id,
        turn_id = result and result.turn_id or header.child_turn_id }
end

function Recovery.repair(session, headers)
    -- 先结算子执行与待消息，再修所选根；不重开模型或其他树。
    for _, header in ipairs(headers) do
        if header.depth > 0 then
            close_turns(session, header)
            local result = activation_result(session, header)
            if result then session.complete_activation(header, result) end
        end
    end
    for _, header in ipairs(headers) do if header.depth == 0 then close_turns(session, header) end end
end

return Recovery
