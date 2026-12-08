local host = require("bridge.host")

local POLICY = table.concat({
    "本会话可以使用团队任务板。",
    "多成员需要共享认领、依赖或统一进度时使用任务板；单次独立调查可直接 subagent，不必为了开启而创建任务。",
    "Lead 与队友共享同一工作目录，写入彼此立即可见。把写入范围记在任务上；范围重叠只是警告，不是锁，也不授予写文件权。",
    "有先后顺序时写入 blockedBy。分配和筛选使用子代理或 list_agents 返回的名字；没有名字时用会话标识。",
    "根可以把任务分给自己或深度为 1 的直接可继续子代理；其他成员自己认领已就绪任务。",
    "流程是列出、读取、带着当前修订认领、做完再完成。任务就绪不会启动负责人，完成也不会拉起下游。",
    "任务变更不会结束 wait_agent，不会写入收件箱，也不会拉起空闲代理。需要别人动手时另发 send_message。",
}, "\n")

local function succeeded(value)
    return { state = "succeeded", value = value }
end

return { inject = { tools = true, agent_team = true }, setup = function(ctx)
    local text = { type = "string", minLength = 1 }
    local task_id = { type = "string", minLength = 1 }
    local scopes = { type = "array", items = { type = "string", minLength = 1 } }
    local blockers = { type = "array", items = task_id }
    local revokes = {}
    local definitions = {
        {
            name = "team_task_create",
            description = "在共享任务板上创建一条无主且待处理的任务",
            properties = { subject = text, description = text, blocked_by = blockers, write_scopes = scopes },
            required = host.array({ "subject", "description" }),
            call = function(turn, call) return succeeded(ctx.agent_team:create(turn, call.arguments)) end,
        },
        {
            name = "team_task_get",
            description = "读取一条共享任务的最新视图",
            properties = { task_id = task_id },
            required = host.array({ "task_id" }),
            call = function(turn, call) return succeeded(ctx.agent_team:get(turn, call.arguments)) end,
        },
        {
            name = "team_task_list",
            description = "按创建顺序列出未删除的共享任务，可按状态、负责人、无主和就绪过滤",
            properties = {
                status = { type = "string", enum = host.array({ "pending", "in_progress", "completed" }) },
                owner = { type = "string", minLength = 1 },
                unowned = { type = "boolean" },
                ready = { type = "boolean" },
                cursor = { type = "integer", minimum = 0 },
                limit = { type = "integer", minimum = 1, maximum = 100 },
            },
            required = host.array(),
            call = function(turn, call) return succeeded(ctx.agent_team:list(turn, call.arguments)) end,
        },
        {
            name = "team_task_update",
            description = "用刚读到的修订比较并交换一条共享任务",
            properties = {
                task_id = task_id,
                expected_revision = { type = "integer", minimum = 1 },
                action = { type = "string", enum = host.array({
                    "claim", "release", "edit", "set_dependencies", "complete", "reopen", "reassign", "delete",
                }) },
                subject = text,
                description = text,
                blocked_by = blockers,
                write_scopes = scopes,
                owner = { type = "string", minLength = 1 },
            },
            required = host.array({ "task_id", "expected_revision", "action" }),
            call = function(turn, call) return succeeded(ctx.agent_team:update(turn, call.arguments)) end,
        },
    }

    local function unbind()
        for name, revoke in pairs(revokes) do revoke(); revokes[name] = nil end
    end

    local function bind()
        if revokes.team_task_create ~= nil then return end
        for _, definition in ipairs(definitions) do
            revokes[definition.name] = ctx.tools:register(ctx, {
                name = definition.name, description = definition.description,
                input_schema = {
                    type = "object", additionalProperties = false, properties = definition.properties,
                    required = definition.required,
                },
                executor = { kind = "lua" },
            }, definition.call)
        end
    end

    local service = {}

    function service:prepare(turn)
        if not ctx.agent_team:is_enabled(turn) then
            unbind()
            return { tools = host.array(), policy = "" }
        end
        bind()
        local names = host.array()
        for _, definition in ipairs(definitions) do names[#names + 1] = definition.name end
        return { tools = names, policy = POLICY }
    end

    function service:policy() return POLICY end

    -- 说明放在第一条，历史接在后面；空说明不改原数组。
    function service:place(messages, policy)
        if type(policy) ~= "string" or policy == "" then return messages end
        local placed = host.array()
        placed[1] = { role = "developer", text = policy }
        for _, message in ipairs(messages) do placed[#placed + 1] = message end
        return placed
    end

    ctx:provide("tool_agent_team", service)
end }
