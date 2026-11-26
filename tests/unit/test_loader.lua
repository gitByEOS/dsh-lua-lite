local Events = require("cordis.events")
local Fiber = require("cordis.fiber")
local Loader = require("cordis.loader")

local function add(id, plugin, config, before)
    return { op = "add", id = id, plugin = plugin, config = config, before = before }
end

local function replace(id, plugin, config)
    return { op = "replace", id = id, plugin = plugin, config = config }
end

local function remove(id)
    return { op = "remove", id = id }
end

local function request(caller, user)
    return { profile = "backend", caller_overlay = caller, user_overlay = user }
end

local function expect_issue(code, result, issue)
    assert(result == nil and issue and issue.code == code, "未收到预期错误：" .. code)
    return issue
end

local function apply(loader, candidate)
    assert(loader:update(candidate))
    assert(loader:step())
end

local function layers_and_preflight()
    local starts, seen = {}, {}
    local function value_service(name)
        return { setup = function(ctx, value)
            table.insert(starts, name)
            ctx:provide(name, value)
        end }
    end
    local settings = value_service("settings")
    settings.validate = function(config)
        return type(config) == "table" and type(config.mode) == "string", "缺少字符串模式"
    end
    local loader = Loader.new({
        plugins = {
            settings = settings, selection = value_service("selection"),
            first = value_service("first"), last = value_service("last"),
            blocked = { setup = function() error("不应启动") end,
                validate = function() coroutine.yield("不允许挂起校验") end },
        },
        bundles = {
            core = { add("config", "settings", { nested = { retained = true } }),
                add("choice", "selection", "base") },
            extras = { replace("choice", "selection", "extra"), add("tail", "last", false) },
        },
        profiles = { backend = { bundles = { "core", "extras" }, overlay = {
            add("head", "first", true, "config"), replace("config", "settings", { mode = "profile", nested = {} }),
        } } },
    })
    expect_issue("assembly_unavailable", loader:run(function() error("不应接纳") end))
    apply(loader, request())
    assert(table.concat(starts, ",") == "first,settings,selection,last")
    loader:run(function(ctx)
        assert(ctx.settings.mode == "profile" and next(ctx.settings.nested) == nil and ctx.selection == "extra")
        assert(ctx.last == false)
    end)

    local user = { replace("config", "settings", { mode = "user", extra = true, nested = { user = true } }) }
    apply(loader, request(nil, user))
    loader:run(function(ctx) assert(ctx.settings.mode == "user" and ctx.settings.extra) end)
    local config = { mode = "caller", nested = { caller = true } }
    assert(loader:update(request({ replace("config", "settings", config), remove("tail") }, user)))
    config.nested.caller = false
    assert(loader:step())
    loader:run(function(ctx)
        seen = ctx.settings
        assert(seen.mode == "caller" and seen.nested.caller and seen.nested.user == nil and seen.extra == nil)
        assert(ctx.last == nil)
    end)

    local cycle = {}; cycle.self = cycle
    local invalid_overlays = {
        { remove("missing") },
        { add("config", "settings", {}) },
        { add("head", "first", true, "missing") },
        { remove("tail"), add("head", "first", true, "tail") },
        { [1] = remove("tail"), [3] = remove("head") },
        { remove("tail"), add("tail", "last", true) },
        { replace("config", "unknown", { mode = "bad" }) },
        { replace("config", "settings", { mode = false }) },
        { add("blocked", "blocked") },
        { replace("config", "settings", cycle) },
        { replace("config", "settings", { mode = function() end }) },
        { replace("config", "settings", setmetatable({}, { __index = function() error("不能执行") end })) },
    }
    local started = #starts
    for _, invalid in ipairs(invalid_overlays) do
        expect_issue("invalid_assembly", loader:update(request(invalid)))
        loader:run(function(ctx) assert(ctx.settings == seen and ctx.last == nil) end)
    end
    expect_issue("invalid_assembly", loader:update({ profile = "missing" }))
    assert(#starts == started)

    apply(loader, request({ replace("config", "settings", { mode = "caller", nested = { caller = true } }),
        remove("tail") }, user))
    loader:run(function(ctx) assert(ctx.settings == seen) end)
    assert(#starts == started)
end

local function invalid_bundle_lists()
    local loader = Loader.new({ plugins = {}, bundles = { core = {} }, profiles = {
        repeated = { bundles = { "core", "core" } }, missing = { bundles = { "missing" } },
    } })
    expect_issue("invalid_assembly", loader:update({ profile = "repeated" }))
    expect_issue("invalid_assembly", loader:update({ profile = "missing" }))
end

local function generations_and_dependencies()
    local trace, independent, listener_calls = {}, {}, 0
    local function note(value) table.insert(trace, value) end
    local function provider(ctx, version)
        note("provider+" .. version)
        ctx:provide("provider", version)
        Events.on(ctx, "observe", function() listener_calls = listener_calls + 1 end)
        return function()
            note("provider-" .. version)
            if version == "old" then coroutine.yield("provider-cleaning") end
        end
    end
    local plugins = {
        consumer = { inject = { provider = true, telemetry = false }, setup = function(ctx)
            local version = ctx.provider
            assert(ctx.telemetry == nil)
            note("consumer+" .. version)
            ctx:provide("consumer", function() return ctx.provider end)
            return function()
                assert(ctx.provider == version)
                note("consumer-" .. ctx.provider)
            end
        end },
        provider = { setup = provider },
        replacement = { setup = function(ctx) return provider(ctx, "new") end },
        independent = { setup = function(ctx)
            assert(independent.fiber == nil)
            independent.fiber = Fiber.of(ctx)
            ctx:provide("independent", independent)
        end },
    }
    loader = Loader.new({ plugins = plugins, bundles = {
        core = { add("consumer", "consumer"), add("provider", "provider", "old"), add("separate", "independent") },
    }, profiles = { backend = { bundles = { "core" } } } })
    apply(loader, request())
    assert(table.concat(trace, ",") == "provider+old,consumer+old")
    local old_operation = coroutine.create(function()
        return loader:run(function(ctx)
            assert(ctx.consumer() == "old")
            assert(loader:update(request({ replace("provider", "replacement") })))
            local done, issue = loader:step()
            assert(done == false and issue.code == "operations_pending" and issue.count == 2)
            coroutine.yield("old-operation")
            Events.emit(ctx, "observe")
            assert(ctx.provider == "old" and ctx.consumer() == "old")
            note("turn-old-done")
            return "settled", nil, 7
        end)
    end)
    local sibling = coroutine.create(function()
        loader:run(function(ctx) assert(ctx.provider == "old"); coroutine.yield("sibling") end)
    end)
    local ok, phase = coroutine.resume(sibling)
    assert(ok and phase == "sibling")
    ok, phase = coroutine.resume(old_operation)
    -- 暂停后不能接单，已接纳的两个操作仍占用旧装配。
    assert(ok and phase == "old-operation")
    expect_issue("update_in_progress", loader:run(function() error("不应接纳") end))
    expect_issue("update_in_progress", loader:update(request()))
    local done, issue = loader:step()
    assert(done == false and issue.code == "operations_pending" and issue.count == 2)
    assert(coroutine.close(sibling))
    done, issue = loader:step()
    assert(done == false and issue.code == "operations_pending" and issue.count == 1)
    assert(table.concat(trace, ",") == "provider+old,consumer+old")
    local _, middle, last
    ok, phase, middle, last = coroutine.resume(old_operation)
    assert(ok and phase == "settled" and middle == nil and last == 7 and listener_calls == 1)
    local step = coroutine.create(function() return loader:step() end)
    ok, phase = coroutine.resume(step)
    assert(ok and phase == "provider-cleaning")
    expect_issue("update_in_progress", loader:step())
    expect_issue("update_in_progress", loader:run(function() error("不应接纳") end))
    assert(table.concat(trace, ",") == "provider+old,consumer+old,turn-old-done,consumer-old,provider-old")
    ok, done, issue = coroutine.resume(step)
    assert(ok and done and issue == nil)
    assert(table.concat(trace, ",") == "provider+old,consumer+old,turn-old-done,consumer-old,provider-old,provider+new,consumer+new")
    loader:run(function(ctx)
        assert(ctx.consumer() == "new" and ctx.independent == independent and independent.fiber.state == "active")
        Events.emit(ctx, "observe")
    end)
    assert(listener_calls == 2)
end

local function removal_of_required_provider()
    local loader = Loader.new({ plugins = {
        provider = { setup = function(ctx) ctx:provide("provider", true) end },
        consumer = { inject = { provider = true }, setup = function(ctx) ctx:provide("consumer", ctx.provider) end },
    }, bundles = { core = { add("provider", "provider"), add("consumer", "consumer") } },
        profiles = { backend = { bundles = { "core" } } },
    })
    apply(loader, request())
    assert(loader:run(function(ctx) return ctx.consumer end) == true)
    assert(loader:update(request({ remove("provider") })))
    local issue = expect_issue("assembly_not_ready", loader:step())
    assert(#issue.entries == 1 and issue.entries[1].id == "consumer" and issue.entries[1].names[1] == "provider")
    expect_issue("assembly_unavailable", loader:run(function() error("不应接纳") end))
    apply(loader, request())
    assert(loader:run(function(ctx) return ctx.consumer end) == true)
end

local function incomplete_assembly()
    local calls, cleaned = 0, 0
    local loader = Loader.new({ plugins = {
        active = { setup = function()
            calls = calls + 1
            return function() cleaned = cleaned + 1 end
        end },
        left = { inject = { right = true }, setup = function(ctx)
            calls = calls + 1
            ctx:provide("left", true)
        end },
        right = { inject = { left = true }, setup = function(ctx)
            calls = calls + 1
            ctx:provide("right", true)
        end },
        missing = { inject = { required = true, optional = false }, setup = function()
            error("未就绪不能激活", 0)
        end },
    }, bundles = { core = { add("left", "left"), add("active", "active"), add("right", "right"),
        add("missing", "missing") } }, profiles = { backend = { bundles = { "core" } } },
    })
    assert(loader:update(request()))
    local issue = expect_issue("assembly_not_ready", loader:step())
    assert(#issue.entries == 3 and issue.entries[1].id == "left" and issue.entries[2].id == "right")
    assert(table.concat(issue.entries[1].names, ",") == "right")
    assert(table.concat(issue.entries[2].names, ",") == "left")
    assert(issue.entries[3].id == "missing" and table.concat(issue.entries[3].names, ",") == "required")
    assert(calls == 1 and cleaned == 1)
    expect_issue("assembly_unavailable", loader:run(function() error("不应接纳") end))
    apply(loader, request({ remove("left"), remove("right"), remove("missing") }))
    assert(calls == 2 and cleaned == 1)
end

local function activation_failure_and_repair()
    local root, log, failure = nil, {}, {}
    local count = 0
    local function probe(ctx, value)
        ctx:provide("probe", value)
        Events.on(ctx, "probe", function() table.insert(log, value) end)
        ctx:effect(function()
            return function()
                table.insert(log, "-" .. value)
                if value == "candidate" then error("候选清理失败", 0) end
            end
        end)
    end
    local loader = Loader.new({ plugins = {
        stable = { setup = function(ctx) count = count + 1; ctx:provide("stable", {}) end },
        probe = { setup = probe },
        broken = { setup = function(ctx)
            ctx:provide("broken", true)
            Events.on(ctx, "probe", function() error("不应残留") end)
            error(failure, 0)
        end },
    }, bundles = { core = { add("stable", "stable"), add("probe", "probe", "old") } },
        profiles = { backend = { bundles = { "core" } } },
    })
    apply(loader, request())
    local stable = loader:run(function(ctx) root = ctx; return ctx.stable end)
    local operation = coroutine.create(function()
        return loader:run(function() error(failure, 0) end)
    end)
    local ok, cause = coroutine.resume(operation)
    assert(not ok and cause == failure)
    assert(loader:update(request({ replace("probe", "probe", "candidate"), add("broken", "broken") })))
    local issue = expect_issue("assembly_activation_failed", loader:step())
    assert(issue.trigger_id == "broken" and issue.cause.failures[1].cause == failure)
    assert(#issue.cleanup_failures == 1 and issue.cleanup_failures[1].id == "probe")
    assert(issue.cleanup_failures[1].cause.failures[1].cause == "候选清理失败")
    expect_issue("assembly_unavailable", loader:run(function() error("不应接纳") end))
    -- 仅测试探针在租约外窥看注册，业务调用必须走 run。
    assert(root.probe == nil and root.broken == nil and root.stable == stable)
    Events.emit(root, "probe")
    assert(table.concat(log, ",") == "-old,-candidate")
    apply(loader, request({ replace("probe", "probe", "fixed") }))
    loader:run(function(ctx)
        assert(ctx.stable == stable and ctx.probe == "fixed" and count == 1)
        Events.emit(ctx, "probe")
    end)
    assert(table.concat(log, ",") == "-old,-candidate,fixed")
end

local function retirement_failure_stops_candidate()
    local builds, cleanups = 0, 0
    local loader = Loader.new({ plugins = { service = { setup = function(ctx, value)
        builds = builds + 1
        ctx:provide("service", value)
        return function()
            cleanups = cleanups + 1
            if value == "old" then error("旧实现清理失败", 0) end
        end
    end } }, bundles = { core = { add("service", "service", "old") } },
        profiles = { backend = { bundles = { "core" } } },
    })
    apply(loader, request())
    local candidate = request({ replace("service", "service", "new") })
    assert(loader:update(candidate))
    local issue = expect_issue("assembly_retirement_failed", loader:step())
    assert(issue.cleanup_failures[1].cause.failures[1].cause == "旧实现清理失败")
    assert(builds == 1 and cleanups == 1)
    expect_issue("assembly_unavailable", loader:run(function() error("不应接纳") end))
    expect_issue("no_pending_update", loader:step())
    apply(loader, candidate)
    assert(builds == 2 and cleanups == 1)
    assert(loader:run(function(ctx) return ctx.service end) == "new")
end

local function close_drains_before_retiring()
    local log = {}
    local loader = Loader.new({ plugins = {
        provider = { setup = function(ctx)
            ctx:provide("provider", true)
            return function() table.insert(log, "provider") end
        end },
        consumer = { inject = { provider = true }, setup = function(ctx)
            return function()
                assert(ctx.provider == true)
                coroutine.yield("cleaning")
                table.insert(log, "consumer")
                error("关闭失败", 0)
            end
        end },
    }, bundles = { core = { add("consumer", "consumer"), add("provider", "provider") } },
        profiles = { backend = { bundles = { "core" } } },
    })
    apply(loader, request())
    local active = coroutine.create(function()
        loader:run(function(ctx)
            coroutine.yield("active")
            assert(ctx.provider == true)
            table.insert(log, "active")
        end)
    end)
    local ok, phase = coroutine.resume(active)
    assert(ok and phase == "active")
    assert(loader:update(request({ remove("consumer") })))
    local done, pending = loader:close()
    assert(done == false and pending.code == "operations_pending" and pending.count == 1)
    expect_issue("assembly_closed", loader:run(function() error("不应接纳") end))
    expect_issue("assembly_closed", loader:update(request()))
    assert(coroutine.resume(active))
    local close = coroutine.create(function() return loader:close() end)
    ok, phase = coroutine.resume(close)
    assert(ok and phase == "cleaning")
    expect_issue("update_in_progress", loader:close())
    local issue
    ok, done, issue = coroutine.resume(close)
    assert(ok and expect_issue("assembly_close_failed", done, issue))
    assert(expect_issue("assembly_close_failed", loader:close()) == issue)
    assert(table.concat(log, ",") == "active,consumer,provider")
end

layers_and_preflight()
invalid_bundle_lists()
generations_and_dependencies()
removal_of_required_provider()
incomplete_assembly()
activation_failure_and_repair()
retirement_failure_stops_candidate()
close_drains_before_retiring()
print("Loader 单测通过")
