local Context = require("cordis.context")
local Fiber = require("cordis.fiber")
local Projection = require("plugins.session_projection")

local function boot()
    local root = Context.new()
    assert(Fiber.new(root, {}, Projection.setup).state == "active")
    return root.session_projection
end

local function test_ac_ps_033()
    local projection = boot()
    projection:register("alpha", function(state, event)
        if event.kind == "bad" then error({ code = "unit_rejected" }, 0) end
        return (state or 0) + event.n
    end)
    projection:register("beta", function(state, event)
        return (state or "") .. event.kind
    end)
    local report = projection:project({
        { kind = "ok", n = 1 },
        { kind = "bad", n = 10 },
        { kind = "later", n = 100 },
    })
    assert(report.alpha.state == 1 and report.alpha.accepted == 1 and report.alpha.error == "unit_rejected")
    assert(report.beta.state == "okbadlater" and report.beta.accepted == 3 and report.beta.error == nil)
end

test_ac_ps_033()
print("投影单测通过")
