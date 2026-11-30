local Values = require("cordis.values")

local Trajectory = {}
local record_fields = {
    "event_id", "seq", "time", "elapsed_ms", "kind", "session_id", "root_session_id", "turn_id", "step",
    "call_id", "name", "target", "operation", "decision", "state", "code", "output_kind",
    "source_event_seqs", "call_ids", "request_id", "purpose", "compaction_id",
}

local function summarize(event)
    local record = {}
    for _, key in ipairs(record_fields) do
        if event[key] ~= nil then record[key] = Values.copy(event[key], 10) end
    end
    if event.kind == "tool_result" then
        record.state, record.code = event.result.state, event.result.code
    end
    return record
end

local function add_timing(item, timing)
    if timing == nil or rawequal(timing, Values.null) then return end
    for key, value in pairs(timing) do item[key] = value end
end

local function model_event(event, model)
    if event.kind == "step_start" then
        model.start_seq, model.step_start_ms = event.seq, event.elapsed_ms
    elseif event.kind == "model_input" then
        model.input_seq = event.seq
    elseif event.kind == "model_output" then
        model.output_seq, model.output_kind = event.seq, event.output_kind
        model.call_ids = event.call_ids
        add_timing(model, event.timing)
    elseif event.kind == "step_end" then
        model.end_seq, model.state, model.code = event.seq, event.state, event.code
        model.lifecycle_duration_ms = event.elapsed_ms - model.step_start_ms
    end
end

local function tool_event(event, tool)
    if event.kind == "tool_queued" then
        tool.call_seq, tool.queued_ms = event.seq, event.elapsed_ms
        tool.step, tool.target = event.step, event.target
    elseif event.kind == "tool_started" then
        tool.dispatch_seq = event.seq
    elseif event.kind == "tool_result" then
        tool.result_seq, tool.state, tool.code = event.seq, event.result.state, event.result.code
        tool.lifecycle_duration_ms = event.elapsed_ms - tool.queued_ms
        add_timing(tool, event.timing)
        if tool.start_ms ~= nil then tool.queue_duration_ms = tool.start_ms - tool.queued_ms end
    end
end

-- 同一事件窗口可重复投影；不执行插件，也不另持有生命周期状态。
function Trajectory.project(events)
    local trace = { version = 2, records = Values.array(), model_steps = Values.array(), tool_calls = Values.array() }
    local models, tools = {}, {}
    for _, event in ipairs(events) do
        trace.records[#trace.records + 1] = summarize(event)
        if event.kind == "accepted" then
            trace.start_seq, trace.session_id, trace.turn_id = event.seq, event.session_id, event.turn_id
        elseif event.kind == "terminal" then
            trace.end_seq, trace.duration_ms = event.seq, event.elapsed_ms
            trace.state, trace.code = event.state, event.code
        end
        if event.purpose ~= "compaction" and event.step ~= nil and (event.kind == "step_start" or event.kind == "model_input"
            or event.kind == "model_output" or event.kind == "step_end") then
            local model = models[event.step]
            if model == nil then
                model = { step = event.step }
                models[event.step], trace.model_steps[#trace.model_steps + 1] = model, model
            end
            model_event(event, model)
        end
        if event.purpose == "compaction" and event.kind == "model_output" then
            trace.compaction_calls = trace.compaction_calls or Values.array()
            local call = { compaction_id = event.compaction_id, output_seq = event.seq,
                input_seq = event.source_event_seqs and event.source_event_seqs[1], state = event.state, code = event.code }
            add_timing(call, event.timing)
            trace.compaction_calls[#trace.compaction_calls + 1] = call
        end
        if event.call_id ~= nil and (event.kind == "tool_queued" or event.kind == "tool_started" or event.kind == "tool_result") then
            local tool = tools[event.call_id]
            if tool == nil then
                tool = { call_id = event.call_id, name = event.name }
                tools[event.call_id], trace.tool_calls[#trace.tool_calls + 1] = tool, tool
            end
            tool_event(event, tool)
        end
    end
    return trace
end

return Trajectory
