local Context = require("cordis.context")
local Fiber = require("cordis.fiber")
local Tools = require("plugins.tools")

local function definition(description)
    return {
        name = "preview_text", description = description,
        input_schema = { type = "object" },
        executor = { module = "tools.preview", export = "run" },
    }
end

local function new_registry(root)
    assert(Fiber.new(root, {}, Tools.setup).state == "active")
    return assert(root.tools)
end

local function expect_error(code, callback)
    local ok, issue = pcall(callback)
    assert(not ok and type(issue) == "table" and issue.code == code, tostring(issue))
end

local function scopes()
    local root = Context.new()
    local registry = new_registry(root)
    local isolated = root:isolate("tools", "独立工具")
    assert(isolated.tools == nil)
    local isolated_registry = new_registry(isolated)
    local another_root = Context.new()
    new_registry(another_root)
    assert(Fiber.new(root, { tools = true }, function(ctx)
        ctx.tools:register(ctx, definition("根域"))
        expect_error("tool_registry_unavailable", function() isolated_registry:list(ctx) end)
    end).state == "active")
    assert(Fiber.new(isolated, { tools = true }, function(ctx)
        ctx.tools:register(ctx, definition("隔离域"))
        expect_error("tool_registry_unavailable", function() registry:register(ctx, definition("越域")) end)
    end).state == "active")
    expect_error("tool_registry_unavailable", function() registry:list(another_root) end)
    assert(registry:get(root, "preview_text").description == "根域")
    assert(isolated_registry:get(isolated, "preview_text").description == "隔离域")
    assert(isolated_registry:get(root:isolate("tools", "独立工具"), "preview_text").description == "隔离域")
end

local function lifecycle()
    local root = Context.new()
    local registry = new_registry(root)
    local revoke, plugin_context
    local failed, issue = Fiber.new(root, { tools = true }, function(ctx)
        ctx.tools:register(ctx, definition("失败项"))
        assert(registry:get(root, "preview_text") == nil)
        error("激活失败")
    end)
    assert(failed.state == "failed" and issue.code == "fiber_lifecycle_failed")
    assert(registry:get(root, "preview_text") == nil)
    local owner = Fiber.new(root, { tools = true }, function(ctx)
        plugin_context = ctx
        revoke = ctx.tools:register(ctx, definition("原注册"))
    end)
    assert(registry:get(root, "preview_text").description == "原注册")
    assert(revoke() and revoke())
    assert(registry:get(root, "preview_text") == nil)
    registry:register(plugin_context, definition("重新注册"))
    assert(revoke())
    assert(registry:get(root, "preview_text").description == "重新注册")
    plugin_context:effect(function()
        return function() coroutine.yield("收尾中") end
    end)

    local cleanup = coroutine.create(function() return owner:dispose() end)
    local ok, step = coroutine.resume(cleanup)
    assert(ok and step == "收尾中" and owner.state == "stopping")
    assert(registry:get(root, "preview_text") == nil and #registry:list(root) == 0)
    assert(coroutine.resume(cleanup))
    assert(owner.state == "disposed")
    expect_error("tool_registry_unavailable", function() registry:list(plugin_context) end)
    assert(Fiber.new(root, { tools = true }, function(ctx)
        ctx.tools:register(ctx, definition("可再次登记"))
    end).state == "active")
    assert(registry:get(root, "preview_text").description == "可再次登记")
end

local function invalid_descriptors()
    local root = Context.new()
    local registry = new_registry(root)
    expect_error("tool_registration_requires_fiber", function() registry:register(root, definition("无所有者")) end)
    local owner = Fiber.new(root, { tools = true }, function(ctx)
        local invalid = {
            function(value) value.name = "../命令" end,
            function(value) value.description = "   " end,
            function(value) value.description = string.char(255) end,
            function(value) value.executor.module = "../local.lua" end,
            function(value) value.executor.module = "tools..preview" end,
            function(value) value.executor.export = function() end end,
            function(value) value.executor.capability = "shell" end,
            function(value) value.input_schema = { type = "string" } end,
            function(value) value.input_schema.values = { [2] = true } end,
            function(value) value.input_schema.values = { true, flag = true } end,
            function(value) value.input_schema.self = value.input_schema end,
            function(value) value.input_schema.bad = math.huge end,
            function(value) value.output_schema = { "不是记录" } end,
            function(value) value.is_concurrency_safe = "false" end,
            function(value) setmetatable(value.input_schema, { __index = { type = "object" } }) end,
        }
        for _, change in ipairs(invalid) do
            local value = definition("无效声明")
            change(value)
            expect_error("invalid_tool_definition", function() ctx.tools:register(ctx, value) end)
        end
        ctx.tools:register(ctx, definition("有效声明"))
    end)
    assert(owner.state == "active")
    assert(registry:get(root, "preview_text").description == "有效声明")
end

local function concurrency_declaration()
    local root = Context.new()
    local registry = new_registry(root)
    assert(Fiber.new(root, { tools = true }, function(ctx)
        local value = definition("排他控制")
        value.is_concurrency_safe = false
        ctx.tools:register(ctx, value)
        value.is_concurrency_safe = true
    end).state == "active")
    local descriptor = registry:get(root, "preview_text")
    assert(descriptor.is_concurrency_safe == false)
    descriptor.is_concurrency_safe = true
    assert(registry:list(root)[1].is_concurrency_safe == false)
end

local suite = { scopes = scopes, lifecycle = lifecycle, invalid_descriptors = invalid_descriptors,
    concurrency_declaration = concurrency_declaration }
if arg[1] then
    assert(suite[arg[1]], "未知工具测试")()
else
    scopes()
    lifecycle()
    invalid_descriptors()
    concurrency_declaration()
end
print("工具注册单测通过")
