local Context = require("cordis.context")

-- 子 Context 只读查询共享根域，两个根互不影响。
do
    local root = Context.new()
    local child = root:extend()
    local independent = Context.new()
    local tools = {}
    child:provide("tools", tools)
    independent:provide("tools", "独立工具")
    assert(root:get("tools") == tools)
    assert(child.tools == tools)
    assert(independent.tools == "独立工具")
    local is_written = pcall(function() child.tools = {} end)
    assert(not is_written and root.tools == tools)
end

-- 隔离只影响指定服务；匿名域不会合并，也不会回落。
do
    local root = Context.new()
    root:provide("tools", "根工具")
    root:provide("logger", "根日志")
    local isolated = root:isolate("tools")
    local other = root:isolate("tools")
    assert(isolated:get("tools") == nil and isolated.tools == nil)
    assert(isolated.logger == "根日志")
    isolated:provide("tools", "私有工具")
    assert(isolated:extend().tools == "私有工具")
    assert(other.tools == nil and root.tools == "根工具")
    assert(isolated:isolate("tools").tools == nil)
end

-- 同标签只在同根、同名时共享；不同标签不共享。
do
    local root = Context.new()
    local shared = root:isolate("tools", "工作区")
    local peer = root:extend():isolate("tools", "工作区")
    local logger = root:isolate("logger", "工作区")
    shared:provide("tools", "共享工具")
    logger:provide("logger", "共享日志")
    assert(peer:get("tools") == "共享工具")
    assert(peer.logger == nil and logger.tools == nil)
    assert(root:isolate("tools", "其他工作区").tools == nil)
    assert(Context.new():isolate("tools", "工作区").tools == nil)
    local is_provided, issue = pcall(peer.provide, peer, "tools", "覆盖工具")
    assert(not is_provided and issue:find("tools", 1, true))
    assert(peer.tools == "共享工具")
end

-- 必需缺失一次返回；可选缺失不阻断，false 是合法实现。
do
    local root = Context.new()
    root:provide("tools", false)
    root:provide("logger", "根日志")
    local view, issue = root:resolve({ tools = true, optional = false, zeta = true, alpha = true })
    assert(view == nil and issue.code == "missing_required_services")
    assert(#issue.names == 2 and issue.names[1] == "alpha" and issue.names[2] == "zeta")

    local dependencies = { tools = true, optional = false }
    view = assert(root:resolve(dependencies))
    dependencies.tools = nil
    assert(view.tools == false and view:extend().tools == false)
    assert(view.optional == nil and view.logger == nil)
    assert(view:get("logger") == "根日志")
    root:provide("optional", "稍后提供")
    assert(view.optional == nil and view:get("optional") == "稍后提供")
    assert(assert(view:resolve({ optional = false })).optional == "稍后提供")
end

-- 显式隔离覆盖同名注入，其他已注入服务不受影响。
do
    local root = Context.new()
    root:provide("tools", "根工具")
    root:provide("logger", "根日志")
    local view = assert(root:resolve({ tools = true, logger = true }))
    local isolated = view:isolate("tools")
    assert(isolated.tools == nil and isolated.logger == "根日志")
    local unresolved, issue = isolated:resolve({ tools = true })
    assert(unresolved == nil and issue.names[1] == "tools")
    isolated:provide("tools", "隔离工具")
    assert(isolated.tools == "隔离工具" and view.tools == "根工具")

    local label = {}
    local shared = root:isolate("tools", label)
    local optional_view = assert(shared:resolve({ tools = false, logger = true }))
    root:isolate("tools", label):provide("tools", "后来提供的同域工具")
    assert(optional_view.tools == nil)
    local explicitly_isolated = optional_view:isolate("tools", label):extend()
    assert(explicitly_isolated.tools == "后来提供的同域工具")
    assert(explicitly_isolated.logger == "根日志")
end

print("Context 单元测试通过")
