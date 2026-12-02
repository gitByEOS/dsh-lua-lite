local Values = require("cordis.values")

local Permission = {}
local levels = { ["read-only"] = 1, ["workspace-write"] = 2, ["danger-full-access"] = 3 }
local presets = {
    ["workspace-write"] = { permission_mode = "workspace-write", approval_policy = "ask" },
    ["danger-full-access"] = { permission_mode = "danger-full-access", approval_policy = "never" },
}

local function optional(value)
    if rawequal(value, Values.null) then return nil end
    return value
end

local function fail(code)
    error({ code = code }, 0)
end

function Permission.is_mode(value)
    return levels[value] ~= nil
end

function Permission.allows(mode, ceiling)
    return Permission.is_mode(mode) and Permission.is_mode(ceiling) and levels[mode] <= levels[ceiling]
end

function Permission.normalize(options)
    local mode = optional(options.permission_mode)
    local approval = optional(options.approval_policy)
    local preset = optional(options.permission_preset)
    if preset ~= nil and (mode ~= nil or approval ~= nil) then fail("permission_configuration_conflict") end
    if preset ~= nil then
        local selected = presets[preset]
        if selected == nil then fail("invalid_permission_preset") end
        return { permission_mode = selected.permission_mode, approval_policy = selected.approval_policy }
    end
    if mode == nil then mode = "read-only" end
    if approval == nil then approval = "ask" end
    if not Permission.is_mode(mode) then fail("invalid_permission_mode") end
    if approval ~= "ask" and approval ~= "never" then fail("invalid_approval_policy") end
    return { permission_mode = mode, approval_policy = approval }
end

return Permission
