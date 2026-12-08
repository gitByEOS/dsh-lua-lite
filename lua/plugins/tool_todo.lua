local host = require("bridge.host")

return { inject = { tools = true, todo = true }, setup = function(ctx)
    local item = {
        type = "object", additionalProperties = false, required = host.array({ "content", "status" }),
        properties = {
            content = { type = "string", minLength = 1 },
            status = { type = "string", enum = host.array({ "pending", "in_progress", "completed" }) },
        },
    }
    ctx.tools:register(ctx, {
        name = "todo_write", description = "整表替换当前 Agent 会话的待办。每条只有内容与状态，后一次成功覆盖前一次",
        input_schema = { type = "object", additionalProperties = false, required = host.array({ "todos" }),
            properties = { todos = { type = "array", items = item } } },
        executor = { kind = "lua" },
    }, function(turn, call) return ctx.todo:write(turn, call) end)
end }
