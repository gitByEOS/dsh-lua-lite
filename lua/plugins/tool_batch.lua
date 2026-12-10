local host = require("bridge.host")
local Values = require("cordis.values")

local Batch = {}

local function fail(code)
    error({ code = code }, 0)
end

local function is_identifier(value)
    return type(value) == "string" and #value <= 128 and value:match("^[A-Za-z0-9_-]+$") ~= nil
end

local function is_arguments(value)
    return type(value) == "table" and getmetatable(value) == nil and Values.table_kind(value) == "record"
end

function Batch.prepare(calls, seen, max_batch_tool_calls)
    if type(calls) ~= "table" or getmetatable(calls) ~= nil or Values.table_kind(calls) ~= "array"
        or #calls == 0 then fail("invalid_tool_batch") end
    if #calls > max_batch_tool_calls then fail("tool_batch_limit") end
    for _, call in ipairs(calls) do
        if type(call) ~= "table" or not is_identifier(call.id) or not is_identifier(call.name)
            or seen[call.id] then fail("invalid_tool_call") end
        if call.raw ~= nil and not Values.is_text(call.raw) then fail("invalid_tool_call") end
        seen[call.id] = true
    end
    return calls
end

local function failed(code)
    return { state = "failed", code = code }
end

local file_tools = { read_file = "name", create_file = "name", edit_file = "name",
    read_image = "file_path", read_skill = "name" }

local function target(call)
    local field = file_tools[call.name]
    local value = field and type(call.arguments) == "table" and call.arguments[field]
    if type(value) ~= "string" or #value > 255 or value:match("^[.]") or value:find("[/\\\\%c]") then return nil end
    return value
end

local function display(call)
    if type(call.arguments) ~= "table" then return nil end
    local field = call.name == "bash" and "command" or file_tools[call.name]
    local value = field and call.arguments[field]
    if type(value) ~= "string" or not utf8.len(value) then return nil end
    return utf8.len(value) > 1024 and value:sub(1, utf8.offset(value, 1025) - 1) .. "…" or value
end

local function start(call, options, source_seq)
    local descriptor, access = options.registry:get(options.context, call.name), options.access(call.name)
    if not descriptor then return failed("unknown_tool") end
    if not access then return failed("permission_denied") end
    if not is_arguments(call.arguments) then return failed("invalid_tool_arguments") end
    local is_allowed = options.authorize(call, access)
    if not options.is_running() then return nil end
    if not is_allowed then return failed("permission_denied") end
    if descriptor.executor.kind == "lua" then options.bind_native(call) end
    options.record("tool_started", { call_id = call.id, name = call.name, display = display(call),
        source_event_seqs = host.array({ source_seq }) })
    options.checkpoint()
    host.await("turn.tool_start", { id = call.id, name = call.name, executor = descriptor.executor, arguments = call.arguments })
end

function Batch.run(calls, options)
    local waiting, results, pending = {}, host.array(), 0
    local images, sources = {}, {}
    local function finish(index, result, measured)
        results[index] = result
        options.record("tool_result", { call_id = calls[index].id, name = calls[index].name, display = display(calls[index]), result = result,
            timing = options.timing(measured), source_event_seqs = host.array({ sources[index] }),
            _private = images[index] and { images = images[index] } or nil })
    end
    local function receive()
        local outcome = host.await("turn.tool_next")
        local index = waiting[outcome.id]
        if not index then fail("tool_result_unexpected") end
        waiting[outcome.id], pending = nil, pending - 1
        images[index] = outcome.images
        finish(index, outcome.result, outcome.timing)
    end
    for index, call in ipairs(calls) do
        sources[index] = options.record("tool_queued", { call_id = call.id, name = call.name, target = target(call), display = display(call),
            source_event_seqs = host.array({ options.source_seq() }) }).seq
    end
    for index, call in ipairs(calls) do
        local access = options.access(call.name)
        local descriptor = options.registry:get(options.context, call.name)
        local is_concurrent = (access == "read" or access == "compute")
            and not (descriptor and descriptor.is_concurrency_safe == false)
        while pending >= options.max_parallel_tool_calls or (pending > 0 and not is_concurrent) do receive() end
        if not options.is_running() then break end
        options.on_call(call)
        local result = start(call, options, sources[index])
        if result then
            finish(index, result)
        elseif options.is_running() then
            waiting[call.id], pending = index, pending + 1
            if not is_concurrent then receive() end
        end
    end
    while pending > 0 do receive() end
    for index in ipairs(calls) do
        if results[index] == nil then finish(index, { state = "cancelled", code = "turn_cancelled" }) end
    end
    return results, images
end

return Batch
