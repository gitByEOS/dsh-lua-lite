local host = require("bridge.host")

return { setup = function(ctx)
    ctx:provide("llm", function(request, preview)
        host.await("turn.model_open", request)
        local batch, usage, identity = nil, nil, nil
        local finish_kind, text_chunks, text_size = nil, {}, 0
        while true do
            local chunk = host.await("turn.model_next")
            if chunk == host.null then break end
            if batch then error({ code = "invalid_model_response" }, 0) end
            if type(chunk) == "table" and chunk.kind == "model_usage" and type(chunk.usage) == "table" then
                if usage ~= nil then error({ code = "invalid_model_response" }, 0) end
                usage = chunk.usage
            elseif type(chunk) == "table" and chunk.kind == "model_identity" then
                if identity ~= nil or type(chunk.prefix_hash) ~= "string" or type(chunk.routing_state) ~= "boolean" then
                    error({ code = "invalid_model_response" }, 0) end
                if chunk.cache_key_hash ~= nil and type(chunk.cache_key_hash) ~= "string" then
                    error({ code = "invalid_model_response" }, 0) end
                identity = { prefix_hash = chunk.prefix_hash, routing_state = chunk.routing_state,
                    cache_key_hash = chunk.cache_key_hash }
            elseif type(chunk) == "table" and chunk.kind == "thinking" and type(chunk.text) == "string" and chunk.text ~= "" then
                preview({ channel = "thinking", text = chunk.text })
            elseif type(chunk) == "table" and chunk.kind == "tool_calls" and type(chunk.calls) == "table" then
                batch = chunk
            elseif type(chunk) == "table" and (chunk.kind == "max_tokens" or chunk.kind == "interrupted") then
                if finish_kind ~= nil then error({ code = "invalid_model_response" }, 0) end
                finish_kind = chunk.kind
            else
                if type(chunk) ~= "string" or chunk == "" then error({ code = "invalid_model_response" }, 0) end
                text_size = text_size + #chunk
                if text_size > 1024 * 1024 or #text_chunks == 4096 then error({ code = "model_output_too_large" }, 0) end
                text_chunks[#text_chunks + 1] = chunk
                preview(table.concat(text_chunks))
            end
        end
        local text = table.concat(text_chunks)
        if finish_kind ~= nil then
            return { text = text, calls = host.array(), usage = usage, cache_identity = identity,
                finish = finish_kind }
        end
        if batch or usage or identity then
            return { text = text, calls = batch and batch.calls or host.array(),
                provider_items = batch and batch.provider_items or nil, usage = usage,
                cache_identity = identity }
        end
        return text
    end)
end }
