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

local function split_lines(text)
    local rows, rest = {}, text
    while true do
        local line, tail = rest:match("^([^\n]*)\n(.*)$")
        if not line then
            if rest ~= "" then rows[#rows + 1] = rest end
            return rows
        end
        rows[#rows + 1] = line
        rest = tail
    end
end

local function bounded_diff(name, old, new)
    local left, right, truncated = split_lines(old), split_lines(new), false
    if #left > 40 then left, truncated = { table.unpack(left, 1, 40) }, true end
    if #right > 40 then right, truncated = { table.unpack(right, 1, 40) }, true end
    local rows, cols = #left, #right
    local scores = {}
    for index = 0, rows do scores[index] = { [0] = 0 } end
    for column = 0, cols do scores[0][column] = 0 end
    for index = 1, rows do
        for column = 1, cols do
            if left[index] == right[column] then scores[index][column] = scores[index - 1][column - 1] + 1
            else scores[index][column] = math.max(scores[index - 1][column], scores[index][column - 1]) end
        end
    end
    local hunk, index, column = {}, rows, cols
    while index > 0 or column > 0 do
        if index > 0 and column > 0 and left[index] == right[column] then
            table.insert(hunk, 1, " " .. left[index])
            index, column = index - 1, column - 1
        elseif column > 0 and (index == 0 or scores[index][column - 1] >= scores[index - 1][column]) then
            table.insert(hunk, 1, "+" .. right[column])
            column = column - 1
        else
            table.insert(hunk, 1, "-" .. left[index])
            index = index - 1
        end
    end
    local lines = { "--- a/" .. name, "+++ b/" .. name, "@@" }
    for _, line in ipairs(hunk) do lines[#lines + 1] = line end
    if truncated then lines[#lines + 1] = "[补丁过长，已截断]" end
    local text = table.concat(lines, "\n")
    if #text > 4096 then text = text:sub(1, 4096) .. "\n[补丁过长，已截断]" end
    return text
end

local function edit_patch(call)
    if call.name ~= "edit_file" or type(call.arguments) ~= "table" then return nil end
    local old, new, name = call.arguments.old_text, call.arguments.new_text, call.arguments.name
    if type(old) ~= "string" or type(new) ~= "string" or not utf8.len(old) or not utf8.len(new) then return nil end
    if type(name) ~= "string" or not utf8.len(name) or name == "" then name = "file" end
    return bounded_diff(name, old, new)
end

local function display(call)
    if type(call.arguments) ~= "table" then return nil end
    local value
    if call.name == "bash" then
        value = call.arguments.command
    elseif call.name == "glob" or call.name == "grep" then
        local path, pattern = call.arguments.path, call.arguments.pattern
        local rooted = type(path) == "string" and path ~= "" and path ~= "." and path ~= "./"
        if rooted and type(pattern) == "string" and pattern ~= "" and pattern ~= path then
            value = path .. " 中 " .. pattern
        elseif rooted then
            value = path
        else
            value = pattern
        end
    else
        local field = file_tools[call.name]
        value = field and call.arguments[field]
    end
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
        local fields = { call_id = calls[index].id, name = calls[index].name, display = display(calls[index]), result = result,
            timing = options.timing(measured), source_event_seqs = host.array({ sources[index] }) }
        local patch = edit_patch(calls[index])
        if patch then fields.patch = patch end
        if images[index] then fields._private = { images = images[index] } end
        options.record("tool_result", fields)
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
