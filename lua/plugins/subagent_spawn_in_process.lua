local host = require("bridge.host")

return { inject = { subagent = true, agent = true }, setup = function(ctx)
    ctx.subagent:register_provider(ctx, "spawn", function(request)
        return host.await("turn.child_start", request)
    end)
end }
