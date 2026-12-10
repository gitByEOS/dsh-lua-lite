local access_by_operation = {
    subagent = "compute", send_message = "compute",
    read_file = "read", read_image = "read", glob = "read", grep = "read",
    read_skill = "read",
    create_file = "write", edit_file = "write", bash = "execute",
    job_output = "compute", job_list = "compute", job_kill = "compute", ask_user = "compute",
    todo_write = "compute", create_goal = "compute", get_goal = "compute", update_goal = "compute",
    team_task_create = "compute", team_task_get = "compute", team_task_list = "compute", team_task_update = "compute",
}

local Values = require("cordis.values")
local decisions = { allow = true, deny = true, requires_approval = true }

local function is_record(value)
    return type(value) == "table" and getmetatable(value) == nil and Values.table_kind(value) == "record"
end

return {
    validate = function(config)
        if config == nil then return true end
        if not is_record(config) then return false, "策略配置必须是对象" end
        for key in pairs(config) do
            if key ~= "tools" then return false, "未知策略字段" end
        end
        if config.tools == nil then return true end
        if not is_record(config.tools) then return false, "工具策略必须是对象" end
        for operation, decision in pairs(config.tools) do
            if access_by_operation[operation] == nil or not decisions[decision] then
                return false, "工具名或策略决策无效"
            end
        end
        return true
    end,
    setup = function(ctx, config)
        local tools = config and config.tools or {}
        ctx:provide("permission_policy", function(request)
            if request.operation == "model" then return "allow" end
            local required_access = access_by_operation[request.operation]
            if required_access == nil or request.access ~= required_access then return "deny" end
            return tools[request.operation] or "allow"
        end)
    end,
}
