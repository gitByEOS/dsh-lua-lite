local Context = require("cordis.context")
local Fiber = require("cordis.fiber")

local function sequence(actual, expected)
    assert(table.concat(actual, ",") == expected, table.concat(actual, ","))
end

local function resume(thread, expected)
    local is_resumed, result = coroutine.resume(thread)
    assert(is_resumed, result)
    assert(result == expected)
end

-- 协作挂起期间，半成品不能满足依赖；同根的并发修改明确拒绝。
do
    local root = Context.new()
    local log, consumer_context = {}
    local consumer = Fiber.new(root, { service = true, optional = false }, function(ctx)
        consumer_context = ctx
        assert(ctx.service == false and ctx.optional == nil)
        log[#log + 1] = "启动依赖者"
    end)
    assert(consumer.state == "pending")
    local provider
    local thread = coroutine.create(function()
        provider = Fiber.new(root, {}, function(ctx)
            ctx:provide("service", false)
            coroutine.yield("等待服务就绪")
            log[#log + 1] = "启动提供方"
        end)
    end)
    resume(thread, "等待服务就绪")
    assert(root.service == nil and consumer.state == "pending" and #log == 0)
    assert(not pcall(root.provide, root, "optional", true) and root.optional == nil)
    assert(Context.new():provide("service", "独立根"))
    resume(thread)
    assert(provider.state == "active" and consumer.state == "active")
    root:provide("optional", true)
    assert(consumer_context.optional == nil)
    sequence(log, "启动提供方,启动依赖者")
end

-- 失败保留原始原因和所有清理失败；失败服务从未触发等待方。
do
    local root, log, tools = Context.new(), {}, {}
    root:provide("tools", tools)
    local waiting = Fiber.new(root, { service = true }, function()
        error("不应启动")
    end)
    local leaked_context
    local setup_error, cleanup_error = {}, {}
    local failed, issue = Fiber.new(root, { tools = true }, function(ctx)
        leaked_context = ctx:extend()
        ctx:provide("service", "半成品")
        ctx:effect(function()
            ctx.tools.probe = function() return "探针" end
            return function()
                ctx.tools.probe = nil
                log[#log + 1] = "第一个"
                error(cleanup_error)
            end
        end)
        assert(ctx.tools.probe() == "探针")
        ctx:effect(function()
            return function()
                log[#log + 1] = "第二个"
                error(false)
            end
        end)
        error(setup_error)
    end)
    assert(failed.state == "failed" and waiting.state == "pending")
    assert(issue.code == "fiber_lifecycle_failed" and #issue.failures == 3)
    assert(issue.failures[1].phase == "setup" and issue.failures[1].cause == setup_error)
    assert(issue.failures[2].phase == "cleanup" and issue.failures[2].cause == false)
    assert(issue.failures[3].phase == "cleanup" and issue.failures[3].cause == cleanup_error)
    assert(issue.failures[1].fiber == failed)
    assert(root.service == nil and leaked_context:get("service") == nil)
    assert(root.tools == tools and tools.probe == nil)
    assert(failed:dispose())
    sequence(log, "第二个,第一个")
end

-- 先关闭公开准入，消费者挂起和报错都不能打破释放顺序。
do
    local root, log = Context.new(), {}
    local service, consume_context, provider_cleanup_error = {}, nil, {}
    local provider = Fiber.new(root, {}, function(ctx)
        ctx:provide("service", service)
        return function()
            assert(log[2] == "中间依赖者" and root.service == nil)
            log[#log + 1] = "提供方"
            error(provider_cleanup_error)
        end
    end)
    local snapshot = assert(root:resolve({ service = true }))
    local consumer = Fiber.new(root, { service = false }, function(ctx)
        consume_context = ctx:extend()
        ctx:provide("derived", true)
        return function()
            assert(consume_context.service == service and consume_context:get("service") == service)
            assert(root.service == nil and snapshot.service == nil)
            log[#log + 1] = "中间依赖者"
        end
    end)
    local leaf = Fiber.new(root, { derived = true }, function(ctx)
        return function()
            assert(ctx.derived == true)
            coroutine.yield("末端收尾挂起")
            assert(ctx.derived == true and consume_context.service == service)
            log[#log + 1] = "末端依赖者"
            error("末端清理失败", 0)
        end
    end)
    local issue
    local thread = coroutine.create(function()
        local is_settled
        is_settled, issue = provider:dispose()
        assert(is_settled)
    end)
    resume(thread, "末端收尾挂起")
    assert(#log == 0 and root.service == nil and root.derived == nil)
    assert(not pcall(provider.dispose, provider))
    resume(thread)
    assert(#issue.failures == 2 and issue.failures[1].cause == "末端清理失败")
    assert(issue.failures[2].cause == provider_cleanup_error)
    assert(provider.state == "disposed" and consumer.state == "disposed" and leaf.state == "disposed")
    root:provide("service", "新实现")
    assert(consume_context.service == nil and consume_context:get("service") == nil and snapshot.service == nil)
    local expired, expiry = consume_context:resolve({ service = true })
    assert(expired == nil and expiry.code == "inactive_context")
    assert(provider:dispose() and consumer:dispose() and leaf:dispose())
    sequence(log, "末端依赖者,中间依赖者,提供方")
end

-- 撤销注册独立于 Fiber 卸载，陈旧句柄不能撤销同名替代者。
do
    local root, log = Context.new(), {}
    local revoke_service = root:provide("service", "旧实现")
    local revoke_registration
    local consumer = Fiber.new(root, { service = true }, function(ctx)
        revoke_registration = ctx:effect(function()
            return function()
                log[#log + 1] = "取消注册"
            end
        end)
        return function()
            assert(ctx.service == "旧实现" and root.service == nil)
            log[#log + 1] = "结束消费"
        end
    end)
    assert(revoke_registration() and revoke_registration())
    assert(revoke_service() and consumer.state == "disposed")
    root:provide("service", "替代实现")
    assert(revoke_service() and root.service == "替代实现")
    sequence(log, "取消注册,结束消费")
end

-- 活跃 Fiber 可撤销自己的单项服务而继续运行。
do
    local root, revoke = Context.new()
    local provider = Fiber.new(root, {}, function(ctx)
        revoke = ctx:provide("service", true)
        ctx:provide("other", true)
    end)
    local consumer = Fiber.new(root, { service = true }, function() end)
    assert(revoke() and provider.state == "active" and consumer.state == "disposed")
    assert(root.service == nil and root.other == true)
    assert(provider:dispose() and root.other == nil)
end

-- 隔离域显式共享，异域或异根的同名增删不触发对方。
do
    local root = Context.new()
    local shared = root:isolate("tools", "共享")
    local other = root:isolate("tools", "独立")
    local separate = Context.new():isolate("tools", "共享")
    local log = {}
    local function watch(scope, label)
        return Fiber.new(scope, { tools = true }, function(ctx)
            assert(ctx.tools == label)
            log[#log + 1] = label
            return function() log[#log + 1] = "释放" .. label end
        end)
    end
    local first = watch(shared, "共享")
    local second = watch(other, "独立")
    local third = watch(separate, "异根")
    local remove = root:extend():isolate("tools", "共享"):provide("tools", "共享")
    assert(first.state == "active" and second.state == "pending" and third.state == "pending")
    separate:provide("tools", "异根")
    assert(remove() and first.state == "disposed" and third.state == "active")
    other:provide("tools", "独立")
    sequence(log, "共享,异根,释放共享,独立")
end

-- 重新进入卸载只受理请求；setup 返回后才清理，等待者不会看见中间状态。
do
    local root, log = Context.new(), {}
    local child
    local waiting = Fiber.new(root, { service = true }, function() error("不应启动") end)
    assert(Fiber.of(root) == nil)
    local fiber, issue = Fiber.new(root, {}, function(ctx)
        local current = Fiber.of(ctx)
        assert(current.state == "loading" and Fiber.of(ctx:extend():isolate("service")) == current)
        ctx:provide("service", true)
        child = Fiber.new(ctx, {}, function() error("子 Fiber 不应启动") end)
        ctx:effect(function()
            assert(current:dispose() == false)
            assert(not pcall(ctx.provide, ctx, "late", true))
            log[#log + 1] = "效果注册结束"
            return function()
                assert(current:dispose() == false)
                log[#log + 1] = "撤销效果"
            end
        end)
        log[#log + 1] = "启动回调结束"
        return function() log[#log + 1] = "撤销启动" end
    end)
    assert(issue == nil and fiber.state == "disposed" and child.state == "disposed")
    assert(waiting.state == "pending" and root.service == nil)
    sequence(log, "效果注册结束,启动回调结束,撤销启动,撤销效果")
end

-- 依赖者在 setup 内撤销其提供方，仍可用旧注入完成初始化及清理。
do
    local root, log = Context.new(), {}
    local provider = Fiber.new(root, {}, function(ctx)
        ctx:provide("service", true)
        return function() log[#log + 1] = "提供方" end
    end)
    local consumer, issue = Fiber.new(root, { service = true }, function(ctx)
        assert(provider:dispose() == false and root.service == nil and ctx.service == true)
        return function()
            assert(ctx.service == true)
            log[#log + 1] = "依赖者"
        end
    end)
    assert(issue == nil and consumer.state == "disposed" and provider.state == "disposed")
    sequence(log, "依赖者,提供方")
end

-- 运行中注册挂起后自卸载，也会回收随后返回的清理函数。
do
    local root, ctx, calls = Context.new(), nil, 0
    local fiber = Fiber.new(root, {}, function(context) ctx = context end)
    local disposer
    local thread = coroutine.create(function()
        disposer = ctx:effect(function()
            coroutine.yield("注册中")
            assert(fiber:dispose() == false)
            return function() calls = calls + 1 end
        end)
    end)
    resume(thread, "注册中")
    assert(not pcall(fiber.dispose, fiber) and calls == 0)
    resume(thread)
    assert(disposer() and calls == 1 and fiber.state == "disposed")
end

-- 父 Fiber 持有子 Fiber，子清理可使用父服务；等待子项也被撤销。
do
    local root, log, active, pending = Context.new(), {}
    local parent = Fiber.new(root, {}, function(ctx)
        ctx:provide("service", true)
        active = Fiber.new(ctx:extend(), { service = true }, function(child)
            return function()
                assert(child.service == true)
                log[#log + 1] = "子项"
            end
        end)
        pending = Fiber.new(ctx, { missing = true }, function() error("不应启动") end)
        return function() log[#log + 1] = "父项" end
    end)
    assert(active.state == "active" and pending.state == "pending")
    assert(parent:dispose() and active.state == "disposed" and pending.state == "disposed")
    local _, issue = root:provide("missing", true)
    assert(issue == nil)
    sequence(log, "子项,父项")
end

-- 一次提供可唤醒多个等待方，各失败归入同一次入口结果。
do
    local root = Context.new()
    local first = Fiber.new(root, { service = true }, function() error("甲", 0) end)
    local second = Fiber.new(root, { service = true }, function() error(nil) end)
    local third = Fiber.new(root, { service = true }, function() end)
    local remove, issue = root:provide("service", true)
    assert(first.state == "failed" and second.state == "failed" and third.state == "active")
    assert(#issue.failures == 2 and issue.failures[1].fiber == first and issue.failures[1].cause == "甲")
    assert(issue.failures[2].fiber == second and issue.failures[2].cause == nil)
    assert(remove() and third.state == "disposed")
end

-- effect 失败回收所属 Fiber，不留下回调失败前创建的注册。
do
    local root, context = Context.new()
    local fiber = Fiber.new(root, {}, function(ctx) context = ctx end)
    local effect, issue = context:effect(function()
        context:provide("partial", true)
        error("注册失败", 0)
    end)
    assert(effect == nil and fiber.state == "failed" and root.partial == nil)
    assert(#issue.failures == 1 and issue.failures[1].phase == "effect")
    assert(issue.failures[1].cause == "注册失败")
end

print("Fiber 单元测试通过")
