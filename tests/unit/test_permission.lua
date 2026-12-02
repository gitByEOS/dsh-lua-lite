local Values = require("cordis.values")
local Loader = require("cordis.loader")
local Policy = require("plugins.permission_policy")
local host = { null = Values.null }

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "应拒绝：" .. code .. "，实际：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function expect_options(actual, mode, approval)
    assert(actual.permission_mode == mode and actual.approval_policy == approval, "有效权限配置不符")
    local count = 0
    for key in pairs(actual) do
        assert(key == "permission_mode" or key == "approval_policy", "执行配置不能保留预设名")
        count = count + 1
    end
    assert(count == 2)
end

local function defaults()
    local Permission = require("plugins.permission")
    expect_options(Permission.normalize({}), "read-only", "ask")
    expect_options(Permission.normalize({ permission_mode = host.null }), "read-only", "ask")
    expect_options(Permission.normalize({ approval_policy = host.null }), "read-only", "ask")
    expect_options(Permission.normalize({ permission_preset = host.null }), "read-only", "ask")
    expect_options(Permission.normalize({ permission_mode = host.null, approval_policy = host.null,
        permission_preset = host.null }), "read-only", "ask")
    expect_options(Permission.normalize({ permission_mode = "workspace-write" }), "workspace-write", "ask")
    expect_options(Permission.normalize({ approval_policy = "never" }), "read-only", "never")
end

local function explicit_options()
    local Permission = require("plugins.permission")
    for _, mode in ipairs({ "read-only", "workspace-write", "danger-full-access" }) do
        for _, approval in ipairs({ "ask", "never" }) do
            local input = { permission_mode = mode, approval_policy = approval }
            local actual = Permission.normalize(input)
            expect_options(actual, mode, approval)
            assert(actual ~= input and input.permission_mode == mode and input.approval_policy == approval)
        end
    end
end

local function presets()
    local Permission = require("plugins.permission")
    local cases = {
        { name = "workspace-write", mode = "workspace-write", approval = "ask" },
        { name = "danger-full-access", mode = "danger-full-access", approval = "never" },
    }
    for _, case in ipairs(cases) do
        local input = { permission_preset = case.name, permission_mode = host.null, approval_policy = host.null }
        local actual = Permission.normalize(input)
        expect_options(actual, case.mode, case.approval)
        local explicit = Permission.normalize({ permission_mode = case.mode, approval_policy = case.approval })
        expect_options(explicit, actual.permission_mode, actual.approval_policy)
        actual.permission_mode, actual.approval_policy = "read-only", "never"
        expect_options(Permission.normalize(input), case.mode, case.approval)
        assert(input.permission_preset == case.name and rawequal(input.permission_mode, host.null))
    end
end

local function invalid_options()
    local Permission = require("plugins.permission")
    local invalid = { "", "auto", "custom", "full", "READ-ONLY", "read-only ", false, true, 0, {}, function() end }
    for _, value in ipairs(invalid) do
        expect_error("invalid_permission_mode", function() Permission.normalize({ permission_mode = value }) end)
        expect_error("invalid_approval_policy", function() Permission.normalize({ approval_policy = value }) end)
        expect_error("invalid_permission_preset", function() Permission.normalize({ permission_preset = value }) end)
    end
    expect_error("invalid_permission_preset", function() Permission.normalize({ permission_preset = "read-only" }) end)
    expect_error("invalid_approval_policy", function() Permission.normalize({ approval_policy = "allow" }) end)
    expect_error("invalid_approval_policy", function() Permission.normalize({ approval_policy = "deny" }) end)
    for _, preset in ipairs({ "workspace-write", "danger-full-access" }) do
        for _, options in ipairs({ { permission_mode = preset }, { approval_policy = "ask" },
            { permission_mode = false }, { approval_policy = false },
            { permission_mode = preset, approval_policy = "ask" } }) do
            options.permission_preset = preset
            expect_error("permission_configuration_conflict", function() Permission.normalize(options) end)
        end
    end
end

local function levels()
    local Permission = require("plugins.permission")
    local modes = { "read-only", "workspace-write", "danger-full-access" }
    for rank, mode in ipairs(modes) do
        assert(Permission.is_mode(mode) == true)
        for ceiling_rank, ceiling in ipairs(modes) do
            assert(Permission.allows(mode, ceiling) == (rank <= ceiling_rank), "权限上限比较方向错误")
        end
    end
    for _, value in ipairs({ host.null, "", "auto", "full", "READ-ONLY", false, true, 1, {}, function() end }) do
        assert(Permission.is_mode(value) == false)
        assert(Permission.allows(value, "danger-full-access") == false)
        assert(Permission.allows("read-only", value) == false)
    end
    assert(Permission.is_mode(nil) == false and Permission.allows(nil, nil) == false)
end

local function default_policy()
    local policy
    Policy.setup({ provide = function(_, name, value)
        assert(name == "permission_policy" and type(value) == "function")
        policy = value
    end })
    local expected = {
        model = "any", subagent = "compute", send_message = "compute",
        preview_text = "read", read_file = "read", read_image = "read",
        create_file = "write", edit_file = "write", bash = "execute",
        job_output = "compute", job_list = "compute", job_kill = "compute",
    }
    for operation, accepted in pairs(expected) do
        for _, access in ipairs({ "read", "write", "execute", "compute", "unknown", host.null }) do
            local request = { operation = operation, access = access }
            local is_allowed = accepted == "any" or access == accepted
            assert(policy(request) == (is_allowed and "allow" or "deny"), "默认策略不符：" .. operation)
        end
        assert(policy({ operation = operation }) == (accepted == "any" and "allow" or "deny"))
    end
    assert(policy({ operation = "unknown", access = "execute" }) == "deny")
    assert(policy({}) == "deny")
    assert(policy({ operation = "bash", access = "execute", approval_policy = "never",
        permission_preset = "unknown" }) == "allow", "默认策略不负责审批与预设")
end

local function configured_policy()
    local policy
    local config = { tools = { read_file = "requires_approval", bash = "deny" } }
    assert(Policy.validate(config))
    Policy.setup({ provide = function(_, _, value) policy = value end }, config)
    assert(policy({ operation = "read_file", access = "read" }) == "requires_approval")
    assert(policy({ operation = "read_file", access = "write" }) == "deny", "配置不能绕过访问类别")
    assert(policy({ operation = "bash", access = "execute" }) == "deny")
    assert(policy({ operation = "model" }) == "allow")
    assert(policy({ operation = "preview_text", access = "read" }) == "allow")
    local invalid = { false, Values.null, Values.array(), { unknown = true }, { tools = false },
        { tools = Values.null }, { tools = Values.array() }, { tools = { model = "deny" } },
        { tools = { unknown = "allow" } }, { tools = { read_file = "ask" } } }
    for _, value in ipairs(invalid) do
        local is_success, is_valid = pcall(Policy.validate, value)
        assert(not is_success or is_valid ~= true, "非法策略配置不能被接纳")
    end
end

local function replaceable_policy()
    local replacement = function() return "requires_approval" end
    local loader = Loader.new({
        plugins = { policy = Policy, replacement = { setup = function(ctx) ctx:provide("permission_policy", replacement) end } },
        bundles = { core = { { op = "add", id = "policy", plugin = "policy" } } },
        profiles = { permission = { bundles = { "core" } } },
    })
    assert(loader:update({ profile = "permission" }) and loader:step())
    loader:run(function(ctx) assert(ctx.permission_policy({ operation = "model" }) == "allow") end)
    assert(loader:update({ profile = "permission", caller_overlay = {
        { op = "replace", id = "policy", plugin = "replacement" },
    } }) and loader:step())
    loader:run(function(ctx)
        assert(ctx.permission_policy == replacement)
        assert(ctx.permission_policy({ operation = "bash", access = "execute" }) == "requires_approval")
    end)
    assert(loader:close())
end

local suite = { defaults = defaults, explicit_options = explicit_options, presets = presets,
    invalid_options = invalid_options, levels = levels, default_policy = default_policy,
    configured_policy = configured_policy, replaceable_policy = replaceable_policy }
if arg[1] then
    assert(suite[arg[1]], "未知权限测试")()
else
    for _, name in ipairs({ "defaults", "explicit_options", "presets", "invalid_options", "levels",
        "default_policy", "configured_policy", "replaceable_policy" }) do suite[name]() end
end
print("权限单测通过")
