local host = require("bridge.host")
local Surface = require("plugins.session_surface")

local ASK = [[把本轮会话收成一个摘要。只输出一个 <summary> 标签。标签内用中文写下：全部用户原句、当前目标、约束、文件及修改、错误与修复、未完成工作、停在哪一步、下一步。
已有摘要里的用户原句必须原样保留。标签内不要再写尖括号。正文不超过 8000 字节。]]

local function fail(code) error({ code = code }, 0) end
local function issue_code(issue)
    return type(issue) == "table" and issue.code or "compaction_failed"
end
local function is_storage(code)
    return type(code) == "string" and code:match("^storage") ~= nil
end

local function extract_summary(response)
    if type(response) ~= "string" then fail("invalid_compaction_summary") end
    local open_tag, close_tag = "<summary>", "</summary>"
    local first = response:find("%S")
    local last = #response
    while last > 0 and response:sub(last, last):match("%s") do last = last - 1 end
    if not first or response:sub(first, first + #open_tag - 1) ~= open_tag
        or response:sub(last - #close_tag + 1, last) ~= close_tag then
        fail("invalid_compaction_summary")
    end
    local inner = response:sub(first + #open_tag, last - #close_tag)
    if inner:find(open_tag, 1, true) or inner:find(close_tag, 1, true)
        or not Surface.has_text(inner) or #inner > 8192 then
        fail("invalid_compaction_summary")
    end
    return inner
end

local function request(messages, turn, id)
    return { messages = messages, session_id = turn.session_id, turn_id = turn.turn_id,
        max_context = turn.max_context, purpose = "compaction", compaction_id = id,
        max_output_tokens = math.max(1, math.min(8192, math.floor(turn.max_context / 8))) }
end

local function outbound(message)
    local copy = { role = message.role, text = message.text }
    if message.tool_calls ~= nil then copy.tool_calls = message.tool_calls end
    if message.tool_call_id ~= nil then copy.tool_call_id = message.tool_call_id end
    if message.result ~= nil then copy.result = message.result end
    if message.images ~= nil then copy.images = message.images end
    if message.provider_items ~= nil then copy.provider_items = message.provider_items end
    return copy
end

local function leading_prompt(events, input_seq)
    local event = events and events[input_seq]
    local prompt = host.array()
    for _, message in ipairs(event and event.messages or {}) do
        if message.role ~= "system" and message.role ~= "developer" then break end
        local copy = outbound(message)
        copy.role = "system"
        prompt[#prompt + 1] = copy
    end
    return prompt
end

local function pack(prompt, nodes)
    local messages = host.array()
    for _, message in ipairs(prompt) do messages[#messages + 1] = message end
    for _, node in ipairs(nodes) do
        for _, message in ipairs(node.messages) do messages[#messages + 1] = outbound(message) end
    end
    messages[#messages + 1] = { role = "user", text = ASK }
    return messages
end

local function tagged(inner)
    local text = "<summary>\n" .. inner .. "\n</summary>"
    if #text > 8192 then fail("invalid_compaction_summary") end
    return text
end

local function summarize(turn, snapshot, callbacks, events)
    local selected, shadowed = {}, {}
    for _, seq in ipairs(snapshot.shadowed_seqs) do shadowed[seq] = true end
    for _, node in ipairs(snapshot.nodes) do
        if shadowed[node.seq] then selected[#selected + 1] = node end
    end
    if #selected == 0 then fail("invalid_compaction_summary") end
    local prompt = leading_prompt(events, snapshot.model_input_seq)
    local first = 1
    local messages
    repeat
        local slice = {}
        for index = first, #selected do slice[#slice + 1] = selected[index] end
        messages = pack(prompt, slice)
        if Surface.request_size(messages) <= turn.max_context then break end
        if first == #selected then fail("context_window_exceeded") end
        first = first + 1
    until false
    callbacks.check_running()
    local response = callbacks.invoke(request(messages, turn, snapshot.compaction_id))
    callbacks.check_running()
    return extract_summary(response)
end

return { inject = { session = true, llm = true }, setup = function(ctx)
    local service = {}

    function service:recover(turn, failure, callbacks)
        if failure.code ~= "context_window_exceeded" or type(turn.max_context) ~= "number" then return "unchanged" end
        callbacks.check_running()
        local snapshot = ctx.session.compaction_snapshot(turn, failure.model_input_seq)
        if not snapshot then return "unchanged" end
        snapshot.compaction_id = turn.turn_id .. ":" .. turn.step
        snapshot.model_input_seq = failure.model_input_seq
        callbacks.record("compaction/start", {
            compaction_id = snapshot.compaction_id, model_input_seq = snapshot.model_input_seq,
            surface_seqs = snapshot.surface_seqs, shadowed_seqs = snapshot.shadowed_seqs,
            retained_seqs = snapshot.retained_seqs,
        })
        local is_success, response = pcall(function()
            local summary = summarize(turn, snapshot, callbacks, ctx.session.raw_events(turn.session_id))
            callbacks.check_running()
            snapshot.text = Surface.checkpoint(tagged(summary)).text
            return ctx.session.commit_compaction(turn, snapshot)
        end)
        if is_success and response then
            for _, event in ipairs(response) do callbacks.publish(event) end
            callbacks.check_running()
            return "replaced"
        end
        local code = is_success and "compaction_not_shorter" or issue_code(response)
        if is_storage(code) then error(response, 0) end
        local is_cancelled = turn.state == "cancelling" or code == "turn_cancelled" or code == "turn_interrupted"
        callbacks.record("compaction/end", { compaction_id = snapshot.compaction_id,
            state = is_cancelled and "cancelled" or "failed", code = is_cancelled and "turn_cancelled" or code })
        if is_cancelled then fail("turn_cancelled") end
        return "unchanged"
    end

    ctx:provide("compaction", service)
end }
