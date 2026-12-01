local host = require("bridge.host")

return { inject = { subagent = true, agent = true }, setup = function(ctx)
    ctx.subagent:register_provider(ctx, "spawn", {
        prepare_continuable = function() return {} end,
    })
end }
