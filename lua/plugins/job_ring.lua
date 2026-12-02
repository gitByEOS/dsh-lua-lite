local Ring = {}
Ring.__index = Ring

local function boundary(text, position)
    while position <= #text and text:byte(position) >= 128 and text:byte(position) < 192 do
        position = position + 1
    end
    return position
end

function Ring.new(capacity)
    assert(math.type(capacity) == "integer" and capacity > 0, "输出容量必须为正整数")
    return setmetatable({ capacity = capacity, size = 0, chunks = {}, first = 1, last = 0,
        channels = { stdout = { offset = 0 }, stderr = { offset = 0 }, log = { offset = 0 } } }, Ring)
end

function Ring:resize(capacity)
    assert(math.type(capacity) == "integer" and capacity > 0, "输出容量必须为正整数")
    self.capacity = capacity
    while self.size > capacity do
        local chunk = self.chunks[self.first]
        local count = boundary(chunk.text, math.min(self.size - capacity, #chunk.text) + 1) - 1
        self.size, chunk.offset = self.size - count, chunk.offset + count
        chunk.text = chunk.text:sub(count + 1)
        if chunk.text == "" then self.chunks[self.first], self.first = nil, self.first + 1 end
    end
end

function Ring:append(channel, text)
    local stream = assert(self.channels[channel], "无效输出通道")
    assert(type(text) == "string" and utf8.len(text), "输出必须是有效UTF-8")
    if text == "" then return end
    if self.first > 1024 then
        local chunks = {}
        for index = self.first, self.last do chunks[#chunks + 1] = self.chunks[index] end
        self.chunks, self.first, self.last = chunks, 1, #chunks
    end
    self.last = self.last + 1
    self.chunks[self.last] = { channel = channel, text = text, offset = stream.offset }
    stream.offset, self.size = stream.offset + #text, self.size + #text
    self:resize(self.capacity)
end

function Ring:read(channel, offset)
    local stream = assert(self.channels[channel], "无效输出通道")
    assert(math.type(offset) == "integer" and offset >= 0, "读取偏移必须为非负整数")
    local pieces, start = {}, nil
    for index = self.first, self.last do
        local chunk = self.chunks[index]
        if chunk.channel == channel and chunk.offset + #chunk.text > offset then
            local position = boundary(chunk.text, math.max(1, offset - chunk.offset + 1))
            start = start or chunk.offset + position - 1
            pieces[#pieces + 1] = chunk.text:sub(position)
        end
    end
    start = start or stream.offset
    return { text = table.concat(pieces), from_offset = start, next_offset = stream.offset,
        is_truncated = offset < start }
end

return Ring
