local host = require("bridge.host")

return { inject = { tools = true, subagent = true }, setup = function(ctx, config)
    config = config or {}
    local model_selection = config.model_selection == true
    local revoke
    ctx.subagent:watch_provider(ctx, "spawn", function(is_available)
        if revoke then revoke(); revoke = nil end
        if not is_available then return end
        local continuation = ctx.subagent:provider_mode("spawn") == "continuable"
            and "；运行中可用send_message引导，结束后可继续其会话" or "；该提供方只执行一次任务，不能接收后续消息"
        local properties = {
            description = { type = "string" }, prompt = { type = "string" },
            name = { type = "string", minLength = 1, maxLength = 32, pattern = "^[a-z][a-z0-9_-]*$",
                description = "必填变量名，在你创建的子代理中唯一；小写字母开头，可含小写字母、数字、连字符和下划线，"
                    .. "最长32字符；不能中文；lead为根代理保留" },
        }
        if model_selection then
            properties.provider = { type = "string" }
            properties.model = { type = "string" }
            properties.reasoning_effort = { type = "string" }
        end
        revoke = ctx.tools:register(ctx, {
            name = "subagent", description = "启动独立子代理执行完整任务；立即返回其名字。你仍在线时，"
                .. "完成通知会自动送达并包含最终回答；若子代理刚向你发送消息，则省略最终回答" .. continuation,
            input_schema = { type = "object", properties = properties,
                required = host.array({ "description", "prompt", "name" }), additionalProperties = false },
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
