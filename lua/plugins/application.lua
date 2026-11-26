return {
    inject = { agent_loop = true },
    setup = function(ctx)
        assert(type(ctx.agent_loop) == "function", "缺少轮次提供方")
        ctx:provide("application", ctx.agent_loop)
        ctx:provide("turn_backend", true)
    end,
}
