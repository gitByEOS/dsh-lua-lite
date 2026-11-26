local Values = {}
local arrays = setmetatable({}, { __mode = "k" })

Values.null = setmetatable({}, {
    __newindex = function() error("空值标记只读", 2) end,
    __metatable = "Cordis null",
})

-- 空表默认是记录；数组标记不改变表结构。
function Values.array(value)
    if value == nil then value = {} end
    assert(type(value) == "table" and getmetatable(value) == nil, "需要普通数组表")
    arrays[value] = true
    return value
end

function Values.is_marked_array(value)
    return arrays[value] == true
end

function Values.is_text(value)
    return type(value) == "string" and utf8.len(value) ~= nil
end

function Values.table_kind(value)
    local count, length, is_record = 0, 0, false
    for key in next, value do
        if math.type(key) == "integer" and key > 0 then
            count, length = count + 1, math.max(key, length)
        else
            assert(Values.is_text(key), "记录键必须是 UTF-8 字符串")
            is_record = true
        end
    end
    local is_marked = Values.is_marked_array(value)
    assert(not is_record or (count == 0 and not is_marked), "不能混用数组索引与记录键")
    assert(count == length, "数组不能有空洞")
    return (count > 0 or is_marked) and "array" or "record"
end

local function copy(value, ancestors, remaining)
    if value == nil or type(value) == "boolean" or Values.is_text(value) or rawequal(value, Values.null) then return value end
    if type(value) == "number" then
        assert(value > -math.huge and value < math.huge, "数值必须有限")
        return value
    end
    assert(type(value) == "table" and getmetatable(value) == nil, "仅接受结构化值与 UTF-8 字符串")
    assert(remaining > 0 and not ancestors[value], "值嵌套过深或包含循环")
    local kind, result = Values.table_kind(value), {}
    ancestors[value] = true
    for key, member in next, value do result[key] = copy(member, ancestors, remaining - 1) end
    ancestors[value] = nil
    return kind == "array" and Values.array(result) or result
end

-- 保留显式空数组与空值，不借用注册方或调用方的表。
function Values.copy(value, depth)
    return copy(value, {}, depth)
end

return Values
