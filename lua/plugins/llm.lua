local host = require("bridge.host")

return { setup = function(ctx)
    ctx:provide("llm", function(request, preview)
        host.await("turn.model_open", request)
        local chunks, size, batch, usage, identity = {}, 0, nil, nil, nil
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
            elseif type(chunk) == "table" and chunk.kind == "tool_calls" and type(chunk.calls) == "table" then
                batch = chunk
            else
                if type(chunk) ~= "string" or chunk == "" then error({ code = "invalid_model_response" }, 0) end
                size = size + #chunk
                if size > 1024 * 1024 or #chunks == 4096 then error({ code = "model_output_too_large" }, 0) end
                chunks[#chunks + 1] = chunk
                preview(table.concat(chunks))
            end
        end
        local text = table.concat(chunks)
        if batch or usage or identity then
            return { text = text, calls = batch and batch.calls or host.array(),
                provider_items = batch and batch.provider_items or nil, usage = usage,
                cache_identity = identity }
        end
        return text
    end)
end }
