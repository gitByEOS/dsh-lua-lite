local Context = require("cordis.context")
local Fiber = require("cordis.fiber")
local Events = require("cordis.events")

local function before(context, setup)
    local fiber, issue = Fiber.new(context, {}, setup)
    assert(issue == nil and fiber.state == "active")
    return fiber
end

local function listener(context, name, callback, options)
    local remove
    local fiber = before(context, function(ctx)
        remove = assert(Events.on(ctx, name, callback, options))
    end)
    return fiber, remove
end

local function trace()
    local steps = {}
    return function(step) steps[#steps + 1] = step end,
        function(expected) assert(table.concat(steps, ",") == expected, table.concat(steps, ",")) end
end

-- 没有接收者谓词时，同名服务的隔离不影响本根监听器。
do
    local root, foreign = Context.new(), Context.new()
    local scoped = root:isolate("事件", "同域")
    local seen, expect = trace()
    listener(root, "事件", function() seen("普通") end)
    listener(root:isolate("无关", "同域"), "事件", function() seen("前插") end, { prepend = true })
    listener(scoped, "事件", function(a, b, c)
        assert(a == "参数" and b == nil and c == 3)
        seen("标签")
    end)
    listener(root:isolate("事件"), "事件", function() seen("全域") end, { global = true, prepend = true })
    listener(foreign, "事件", function() error("不同根不应相互分派") end, { global = true })
    Events.emit(root, "事件", "参数", nil, 3)
    Events.emit(root:isolate("事件"), "事件", "参数", nil, 3)
    expect("全域,前插,普通,标签,全域,前插,普通,标签")
    assert(not pcall(Events.on, root, "事件", function() end))
end

-- 谓词由接收者提供，可用与事件异名的服务键区分；global 不调用谓词。
do
    local root, foreign = Context.new(), Context.new()
    local scoped = root:isolate("工具", "工作区")
    local seen, expect = trace()
    local registered, global_context, foreign_context = {}, nil, nil
    local receiver
    before(root, function(ctx)
        registered[ctx] = true
        Events.on(ctx, "变更", function() seen("根域") end)
    end)
    before(scoped, function(ctx)
        registered[ctx] = true
        Events.on(ctx, "变更", function() seen("工作区") end, { prepend = true })
    end)
    before(root, function(ctx)
        global_context = ctx
        Events.on(ctx, "变更", function() seen("全域") end, { global = true })
    end)
    before(foreign, function(ctx)
        foreign_context = ctx
        Events.on(ctx, "变更", function() error("global 不能跨根") end, { global = true })
    end)
    local filtered = root:with_event_filter(function(source, target)
        assert(source == receiver and registered[target])
        assert(target ~= global_context and target ~= foreign_context)
        return source:shares_scope(target, "工具")
    end)
    receiver = assert(filtered:extend():isolate("工具", "工作区"):resolve({}))
    Events.emit(receiver, "变更")
    Events.emit(receiver:with_event_filter(nil), "变更")
    expect("工作区,全域,工作区,根域,全域")
    assert(not receiver:shares_scope(foreign, "工具"))
end

-- 注册中的监听器不提前可见，失败启动和退场立即关闭准入。
do
    local root = Context.new()
    local seen, expect = trace()
    local cause = {}
    local fiber, issue = Fiber.new(root, {}, function(ctx)
        assert(Events.on(ctx, "事件", function() error("启动失败的监听器不可见") end))
        Events.emit(root, "事件")
        error(cause, 0)
    end)
    assert(fiber.state == "failed" and issue.failures[1].cause == cause)
    Events.emit(root, "事件")
    local owner = before(root, function(ctx)
        assert(Events.on(ctx, "事件", function() seen("活跃") end))
        return function()
            Events.emit(root, "事件")
            seen("清理")
        end
    end)
    Events.emit(root, "事件")
    assert(owner:dispose())
    Events.emit(root, "事件")
    expect("活跃,清理")
end

-- 相同回调各自归属；分派期间新增只影响下一次。
do
    local root = Context.new()
    local seen, expect = trace()
    local remove_later
    listener(root, "事件", function()
        seen("变更")
        if remove_later then
            assert(remove_later())
            remove_later = nil
            listener(root, "事件", function() seen("新增") end, { prepend = true })
        end
    end)
    local callback = function() seen("保留") end
    local _, remove = listener(root, "事件", callback)
    remove_later = remove
    listener(root, "事件", callback)
    Events.emit(root, "事件")
    Events.emit(root, "事件")
    assert(remove())
    expect("变更,保留,新增,变更,保留")
end

-- 生命周期重入可延后回收，但手动撤销已经挡住后续分派。
do
    local root = Context.new()
    local _, remove = listener(root, "事件", function() error("撤销受理后不应进入") end)
    before(root, function()
        local settled = remove()
        assert(settled == false)
        Events.emit(root, "事件")
    end)
    assert(remove())
end

-- emit 不驱动句柄，bail 使用首个有效值且原样返回句柄。
do
    local root = Context.new()
    local seen, expect = trace()
    local work = coroutine.create(function() seen("异步工作") end)
    listener(root, "发出", function() seen("发出一"); return work end)
    listener(root, "发出", function() seen("发出二") end)
    Events.emit(root, "发出")
    assert(coroutine.status(work) == "suspended")
    listener(root, "短路", function() seen("空缺") end)
    listener(root, "短路", function() seen("空值"); return Events.null end)
    listener(root, "短路", function() seen("否值"); return false end)
    listener(root, "短路", function(value) seen("值"); return value end)
    listener(root, "短路", function() error("有效值后不应进入") end)
    assert(Events.bail(root, "短路", 0) == 0)
    assert(Events.bail(root, "短路", "") == "")
    assert(Events.bail(root, "短路", work) == work)
    expect("发出一,发出二,空缺,空值,否值,值,空缺,空值,否值,值,空缺,空值,否值,值")
    assert(coroutine.resume(work))
end

-- 同步或中间件失败原样抛出，空分派不制造结果。
do
    local root = Context.new()
    local cause = {}
    local function fail() error(cause, 0) end
    local function forbidden() error("同步失败后不应进入") end
    listener(root, "失败", fail)
    listener(root, "失败", forbidden)
    for _, dispatch in ipairs({ Events.emit, Events.bail }) do
        local is_success, issue = pcall(dispatch, root, "失败")
        assert(not is_success and issue == cause)
    end
    local is_success, issue = pcall(Events.waterfall, root, "失败", forbidden)
    assert(not is_success and issue == cause)
    assert(not pcall(Events.waterfall, root, "空分派"))
    assert(Events.emit(root, "空分派") == nil and Events.bail(root, "空分派") == nil)
    assert(Events.serial(root, "空分派") == nil and Events.parallel(root, "空分派") == nil)
    assert(Events.waterfall(root, "空分派", function() return 42 end) == 42)
end

-- serial 完成当前句柄后才选下一项，也按 Lua 原始错误短路。
do
    local root = Context.new()
    local seen, expect = trace()
    local cause = {}
    listener(root, "依次", function() seen("空缺") end)
    listener(root, "依次", function() seen("空值"); return Events.null end)
    listener(root, "依次", function()
        return coroutine.create(function()
            local cleanup <close> = setmetatable({}, { __close = function() seen("关闭") end })
            seen("第一开始")
            coroutine.yield()
            seen("第一结算")
            return false
        end)
    end)
    listener(root, "依次", function(value)
        seen("第二")
        return coroutine.create(function()
            if not value then error(cause, 0) end
            return value
        end)
    end)
    listener(root, "依次", function() error("结果或失败后不应进入") end)
    assert(Events.serial(root, "依次", "") == "")
    assert(Events.serial(root, "依次", 0) == 0)
    local is_success, issue = pcall(Events.serial, root, "依次", false)
    assert(not is_success and issue == cause)
    expect(("空缺,空值,第一开始,第一结算,关闭,第二,"):rep(2) .. "空缺,空值,第一开始,第一结算,关闭,第二")
end

-- parallel 交错运行直接回调与句柄，失败也关闭 Lua 局部资源。
do
    local root = Context.new()
    local seen, expect = trace()
    local slow_cause, fast_cause = {}, {}
    listener(root, "并行", function()
        return coroutine.create(function()
            local cleanup <close> = setmetatable({}, { __close = function(_, reason)
                assert(reason == slow_cause)
                seen("慢关闭")
            end })
            seen("慢开始")
            coroutine.yield()
            seen("慢失败")
            error(slow_cause, 0)
        end)
    end)
    listener(root, "并行", function()
        seen("快失败")
        error(fast_cause, 0)
    end)
    listener(root, "并行", function()
        seen("正常开始")
        coroutine.yield()
        seen("正常继续")
        coroutine.yield()
        seen("正常完成")
    end)
    listener(root, "并行", function() error(nil, 0) end)
    local is_success, issue = pcall(Events.parallel, root, "并行")
    assert(not is_success and issue.code == "event_parallel_failed" and issue.name == "并行")
    assert(issue.failures.n == 3 and issue.failures[1] == slow_cause and issue.failures[2] == fast_cause)
    assert(issue.failures[3] == nil)
    expect("慢开始,快失败,正常开始,慢失败,慢关闭,正常继续,正常完成")
end

-- 句柄不能交给两个监听器驱动，也不能驱动已结束或正在运行的线程。
do
    local root = Context.new()
    local seen, expect = trace()
    local work = coroutine.create(function()
        seen("开始")
        coroutine.yield()
        seen("完成")
    end)
    for _ = 1, 2 do listener(root, "共享", function() return work end) end
    local is_success, issue = pcall(Events.parallel, root, "共享")
    assert(not is_success and issue.failures.n == 1 and issue.failures[1].code == "event_invalid_handle")
    expect("开始,完成")
    local main = coroutine.running()
    listener(root, "无效", function(value) return value end)
    for _, value in ipairs({ main, work }) do
        is_success, issue = pcall(Events.serial, root, "无效", value)
        assert(not is_success and issue.code == "event_invalid_handle")
    end
end

-- 已开始的回调继续结算；卸载或撤销未开始项不影响在途计数。
do
    local root = Context.new()
    local seen, expect = trace()
    local in_flight, queued, remove_queued
    in_flight = listener(root, "结算", function()
        seen("开始")
        coroutine.yield()
        assert(in_flight.state == "disposed")
        seen("结算")
    end)
    listener(root, "结算", function()
        assert(in_flight:dispose() and queued:dispose() and remove_queued())
        seen("关准入")
    end)
    queued = listener(root, "结算", function() error("卸载后不应进入") end)
    local owner
    owner, remove_queued = listener(root, "结算", function() error("撤销后不应进入") end)
    Events.parallel(root, "结算")
    assert(owner.state == "active")
    expect("开始,关准入,结算")
end

-- 事件轮转不绕过 Fiber 同根写限制；挂起清理仍可完成。
do
    local root = Context.new()
    local seen, expect = trace()
    local owner = before(root, function()
        return function()
            seen("清理开始")
            assert(coroutine.yield("仅让出") == nil)
            seen("清理完成")
        end
    end)
    listener(root, "卸载", function() assert(owner:dispose()) end)
    listener(root, "卸载", function()
        seen("其他协程")
        root:provide("同根并发写", true)
    end)
    local is_success, issue = pcall(Events.parallel, root, "卸载")
    assert(not is_success and issue.failures.n == 1)
    assert(issue.failures[1]:find("同根 Fiber 正在另一协程结算", 1, true))
    assert(owner.state == "disposed" and root:get("同根并发写") == nil)
    assert(root:provide("结算后可写", true))
    expect("清理开始,其他协程,清理完成")
end

-- waterfall 外到内，短路和复用 next 都不能误调用内层。
do
    local root = Context.new()
    local seen, expect = trace()
    local deferred, remove_inner
    listener(root, "包装", function(mode, empty, next)
        assert(empty == nil)
        seen("外进")
        if mode == "稍后" then deferred = next; return end
        local result, other = next()
        if mode == "重复" then next() end
        seen("外出")
        return result, other
    end, { prepend = true })
    local middle = listener(root, "包装", function(mode, _, next)
        if mode == "短路" then return "已拦截" end
        if mode == "撤销" then assert(remove_inner()) end
        seen("中间")
        return next()
    end)
    local _, remove = listener(root, "包装", function(_, _, next)
        seen("内层")
        return next()
    end)
    remove_inner = remove
    local function inner()
        seen("终点")
        return nil, 9
    end
    local result, other = Events.waterfall(root, "包装", "通过", nil, inner)
    assert(result == nil and other == 9)
    assert(Events.waterfall(root, "包装", "短路", nil, inner) == "已拦截")
    local is_success, issue = pcall(Events.waterfall, root, "包装", "重复", nil, inner)
    assert(not is_success and issue:find("next", 1, true))
    Events.waterfall(root, "包装", "撤销", nil, inner)
    Events.waterfall(root, "包装", "稍后", nil, inner)
    assert(middle:dispose())
    deferred()
    assert(not pcall(deferred))
    expect("外进,中间,内层,终点,外出,外进,外出,外进,中间,内层,终点,外进,中间,终点,外出,外进,终点")
end

print("事件分派测试通过")
