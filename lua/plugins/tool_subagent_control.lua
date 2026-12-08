local host = require("bridge.host")

return { inject = { tools = true, subagent = true, agent = true }, setup = function(ctx)
    ctx.tools:register(ctx, {
        name = "send_message", description = "给同一协作树中的代理发送消息；忙碌时下一步骤接纳，空闲时开始新轮次，只返回送达确认",
        input_schema = { type = "object", properties = {
            agent = { type = "string", description = "接收者名称、lead或同树会话ID" },
            message = { type = "string", description = "交给接收者的完整消息" },
        }, required = host.array({ "agent", "message" }), additionalProperties = false },
        executor = { kind = "lua" }, is_concurrency_safe = false,
    }, function(turn, call)
        local sender = ctx.agent:require_agent(turn.session_id)
        if turn.state ~= "running" then error({ code = "turn_cancelled" }, 0) end
        local result = ctx.subagent:send_message(sender, call.arguments, call.id,
            function() return turn.state == "running" end)
        return { state = "succeeded", value = result }
    end)
end }
