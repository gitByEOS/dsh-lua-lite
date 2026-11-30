local host = require("bridge.host")
local Values = require("cordis.values")

local Surface = {}
local checkpoint_prefix = "以下为历史摘要，继续处理后续保留消息\n\n"

function Surface.has_text(text)
    if type(text) ~= "string" or utf8.len(text) == nil then return false end
    for _, code in utf8.codes(text) do
        local is_blank = (code >= 9 and code <= 13) or code == 32 or code == 133 or code == 160
            or code == 5760 or (code >= 8192 and code <= 8202) or code == 8232 or code == 8233
            or code == 8239 or code == 8287 or code == 12288
        if not is_blank then return true end
    end
    return false
end

function Surface.is_checkpoint(text)
    if type(text) ~= "string" or text:sub(1, #checkpoint_prefix) ~= checkpoint_prefix then return false end
    local summary = text:sub(#checkpoint_prefix + 1)
    return Surface.has_text(summary) and #summary <= 8192
end

local function image_summaries(images)
    if images == nil or rawequal(images, host.null) then return nil end
    local summaries = host.array()
    for index, image in ipairs(images) do
        summaries[index] = { media_type = image.media_type, size_bytes = image.size_bytes, sha256 = image.sha256 }
    end
    return summaries
end

function Surface.public_messages(messages)
    local result = host.array()
    for index, message in ipairs(messages) do
        result[index] = Values.copy({ role = message.role, text = message.text,
            tool_calls = message.tool_calls, tool_call_id = message.tool_call_id, result = message.result,
            images = image_summaries(message.images), source = message.source }, 60)
    end
    return result
end

local escapes = { ['"'] = '\\"', ['\\'] = '\\\\', ['\b'] = '\\b', ['\f'] = '\\f',
    ['\n'] = '\\n', ['\r'] = '\\r', ['\t'] = '\\t' }

local function quote(value)
    assert(utf8.len(value), "JSON 字符串必须是合法 UTF-8")
    return '"' .. value:gsub('[%z\1-\31\\"]', function(character)
        return escapes[character] or string.format("\\u%04x", character:byte())
    end) .. '"'
end

local function encode(value, ancestors, depth)
    if value == nil or rawequal(value, host.null) then return "null" end
    if type(value) == "string" then return quote(value) end
    if type(value) == "boolean" then return tostring(value) end
    if type(value) == "number" then
        assert(value > -math.huge and value < math.huge, "JSON 数值必须有限")
        return math.type(value) == "integer" and tostring(value) or string.format("%.17g", value)
    end
    assert(type(value) == "table" and getmetatable(value) == nil, "JSON 只接受结构化值")
    assert(depth > 0 and not ancestors[value], "JSON 不能包含循环或过深嵌套")
    local kind, parts = Values.table_kind(value), {}
    ancestors[value] = true
    if kind == "array" then
        for index, member in ipairs(value) do parts[index] = encode(member, ancestors, depth - 1) end
    else
        local keys = {}
        for key in pairs(value) do keys[#keys + 1] = key end
        table.sort(keys)
        for index, key in ipairs(keys) do parts[index] = quote(key) .. ":" .. encode(value[key], ancestors, depth - 1) end
    end
    ancestors[value] = nil
    local opening, closing = kind == "array" and "[" or "{", kind == "array" and "]" or "}"
    return opening .. table.concat(parts, ",") .. closing
end

function Surface.encode(value) return encode(value, {}, 64) end
function Surface.request_size(messages) return #Surface.encode(Surface.public_messages(messages)) end

function Surface.material(nodes)
    local result = host.array()
    for _, node in ipairs(nodes) do
        local names = {}
        for _, message in ipairs(node.messages) do
            for _, call in ipairs(message.tool_calls or {}) do names[call.id] = call.name end
        end
        for index, message in ipairs(node.messages) do
            local fields = Surface.public_messages({ message })[1]
            fields.source_seq, fields.message_index = node.seq, index
            fields.tool_name = names[message.tool_call_id]
            local source = { source_seq = node.seq, message_index = index, role = message.role,
                tool_call_id = message.tool_call_id, tool_name = names[message.tool_call_id] }
            result[#result + 1] = { text = Surface.encode(fields), source = source }
            for image_index, image in ipairs(message.images or {}) do
                result[#result + 1] = { text = Surface.encode({ source_seq = node.seq,
                    message_index = index, image_index = image_index, role = message.role,
                    tool_call_id = message.tool_call_id }), source = source, images = host.array({ image }) }
            end
        end
    end
    return result
end

function Surface.checkpoint(text)
    assert(Surface.has_text(text) and #text <= 8192,
        "摘要必须是有界非空 UTF-8 文本")
    return { role = "user", text = checkpoint_prefix .. text }
end

return Surface
