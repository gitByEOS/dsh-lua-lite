local host = require("bridge.host")

local function fail(code) error({ code = code }, 0) end
local function present(value) return value ~= nil and not rawequal(value, host.null) end

local function arguments_of(arguments)
    if type(arguments) ~= "table" then fail("invalid_bash_arguments") end
    for key in pairs(arguments) do
        if key ~= "command" and key ~= "background" and key ~= "timeout_ms" then fail("invalid_bash_arguments") end
    end
    if type(arguments.command) ~= "string" or not arguments.command:find("%S")
        or arguments.command:find("\0", 1, true) or not utf8.len(arguments.command) then fail("invalid_bash_arguments") end
    if present(arguments.background) and type(arguments.background) ~= "boolean" then fail("invalid_bash_arguments") end
    if present(arguments.timeout_ms) and (math.type(arguments.timeout_ms) ~= "integer"
        or arguments.timeout_ms < 1 or arguments.timeout_ms > 86400000) then fail("invalid_bash_arguments") end
    return { command = arguments.command, background = arguments.background == true,
        timeout_ms = present(arguments.timeout_ms) and arguments.timeout_ms or nil }
end

local DEFAULT_TIMEOUT_MS, MAX_TIMEOUT_MS = 120000, 600000

local function foreground_timeout(timeout_ms)
    if timeout_ms == nil or timeout_ms > MAX_TIMEOUT_MS then return timeout_ms == nil and DEFAULT_TIMEOUT_MS or MAX_TIMEOUT_MS end
    return timeout_ms
end

local function command_label(command)
    if #command > 200 then return command:sub(1, utf8.offset(command, 0, 201) - 1) end
    return command
end

return { inject = { tools = true, jobs = true }, setup = function(ctx)
    ctx.tools:register(ctx, { name = "bash", description = "前台使用会话持久Bash，未传期限等待120秒，上限600秒，到期转入后台并返回任务标识；后台继承启动目录和已导出环境独立运行，不回写前台状态",
        input_schema = { type = "object", properties = {
            command = { type = "string", minLength = 1 }, background = { type = "boolean" },
            timeout_ms = { type = "integer", minimum = 1, maximum = 86400000 },
        }, required = host.array({ "command" }), additionalProperties = false }, executor = { kind = "lua" },
    }, function(turn, call)
        if turn.state ~= "running" then fail("turn_cancelled") end
        local arguments = arguments_of(call.arguments)
        host.await("turn.shell_prepare", { permission_mode = turn.permission_mode })
        if turn.state ~= "running" then fail("turn_cancelled") end
        if arguments.background then
            local label = command_label(arguments.command)
            local receipt = ctx.jobs:start(turn, { kind = "bash", label = label,
                tool_call = { call_id = call.id, name = "bash" }, run = function(job)
                    return { cancel = function() end,
                        done = function()
                            if job.is_cancelled() then return {} end
                            local result = host.await("turn.shell_execute", { owner = turn.session_id, token = job.job_id,
                                command = arguments.command, permission_mode = turn.permission_mode,
                                timeout_ms = arguments.timeout_ms, background = true })
                            return { exit_code = result.exit_code, is_truncated = result.is_truncated }
                        end }
                end })
            return { state = "succeeded", value = receipt }
        end
        local token = host.await("turn.resource_id", {})
        local timeout_ms = foreground_timeout(arguments.timeout_ms)
        local result = host.await("turn.shell_execute", { owner = turn.session_id, token = token,
            command = arguments.command, permission_mode = turn.permission_mode,
            timeout_ms = timeout_ms, promote = true })
        if not result.promoted then return { state = "succeeded", value = result } end
        local is_started, receipt = pcall(function()
            return ctx.jobs:start(turn, { kind = "bash", label = command_label(arguments.command),
                tool_call = { call_id = call.id, name = "bash" }, run = function(job)
                    return { cancel = function() host.await("turn.shell_cancel", { token = token }) end,
                        done = function()
                            if job.is_cancelled() then return {} end
                            local settled = host.await("turn.shell_join", { owner = turn.session_id, token = token })
                            return { exit_code = settled.exit_code, is_truncated = settled.is_truncated }
                        end }
                end })
        end)
        if not is_started then
            pcall(function() host.await("turn.shell_cancel", { token = token }) end)
            error(receipt, 0)
        end
        return { state = "succeeded", value = { promoted = true, job_id = receipt.job_id,
            stdout = result.stdout, stderr = result.stderr, is_truncated = result.is_truncated,
            timeout_ms = timeout_ms } }
    end)
end }
