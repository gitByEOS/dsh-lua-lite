local host = require("bridge.host")

return { inject = { tools = true, jobs = true }, setup = function(ctx)
    local definitions = {
        { name = "job_list", description = "查看当前会话的后台任务及状态", method = "list",
            properties = {}, required = host.array() },
        { name = "job_output", description = "读取后台任务新增输出；可等待完成或新消息，读取不会停止任务", method = "output",
            properties = { job_id = { type = "string" }, wait_ms = { type = "integer", minimum = 0, maximum = 300000 } },
            required = host.array({ "job_id" }) },
        { name = "job_kill", description = "请求停止当前会话的后台任务；资源退出前仍显示正在停止", method = "kill",
            properties = { job_id = { type = "string" }, reason = { type = "string", minLength = 1 } },
            required = host.array({ "job_id" }) },
    }
    for _, definition in ipairs(definitions) do
        ctx.tools:register(ctx, { name = definition.name, description = definition.description,
            input_schema = { type = "object", properties = definition.properties,
                required = definition.required, additionalProperties = false }, executor = { kind = "lua" },
        }, function(turn, call)
            if turn.state ~= "running" then error({ code = "turn_cancelled" }, 0) end
            local arguments = call.arguments
            if definition.method == "list" then
                if type(arguments) ~= "table" or next(arguments) ~= nil then error({ code = "invalid_job_arguments" }, 0) end
                return { state = "succeeded", value = ctx.jobs:list(turn.session_id) }
            end
            return { state = "succeeded", value = ctx.jobs[definition.method](ctx.jobs, turn.session_id, arguments, turn) }
        end)
    end
    ctx.jobs:register_controller(ctx)
end }
