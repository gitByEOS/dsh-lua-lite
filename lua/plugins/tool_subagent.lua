local host = require("bridge.host")

return { inject = { tools = true, subagent = true }, setup = function(ctx, config)
    config = config or {}
    local model_selection = config.model_selection == true
    local revoke
    ctx.subagent:watch_provider(ctx, "spawn", function(is_available)
        if revoke then revoke(); revoke = nil end
        if not is_available then return end
        local continuation = ctx.subagent:provider_mode("spawn") == "continuable"
            and "；可用send_message继续其会话" or "；该提供方只执行一次任务"
        local properties = {
            description = { type = "string" }, prompt = { type = "string" }, name = { type = "string" },
        }
        if model_selection then
            properties.provider = { type = "string" }
            properties.model = { type = "string" }
            properties.reasoning_effort = { type = "string" }
        end
        revoke = ctx.tools:register(ctx, {
            name = "subagent", description = "启动独立子代理执行完整任务；立即返回启动回执，完成后另行通知" .. continuation,
            input_schema = { type = "object", properties = properties,
                required = host.array({ "description", "prompt" }), additionalProperties = false },
            executor = { kind = "lua" },
        }, function(turn, call)
            if not model_selection then
                local arguments = call.arguments
                if arguments.provider ~= nil or arguments.model ~= nil or arguments.reasoning_effort ~= nil then
                    error({ code = "invalid_subagent_arguments" }, 0)
                end
            end
            return ctx.subagent:start("spawn", turn, call)
        end)
    end)
end }
