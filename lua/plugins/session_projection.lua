local function fail(code)
    error({ code = code }, 0)
end

return { setup = function(ctx)
    local units = {}
    local service = {}

    function service:register(key, apply)
        if type(key) ~= "string" or not key:match("^[A-Za-z0-9_-]+$") or units[key] or type(apply) ~= "function" then
            fail("invalid_projection")
        end
        units[key] = { apply = apply, state = nil, accepted = 0, error = nil, stopped = false }
    end

    function service:project(events)
        if type(events) ~= "table" then fail("invalid_projection") end
        local order = {}
        for key in pairs(units) do order[#order + 1] = key end
        table.sort(order)
        for _, event in ipairs(events) do
            for _, key in ipairs(order) do
                local unit = units[key]
                if not unit.stopped then
                    local is_applied, result = pcall(unit.apply, unit.state, event)
                    if is_applied then
                        unit.state, unit.accepted = result, unit.accepted + 1
                    else
                        unit.stopped = true
                        unit.error = type(result) == "table" and type(result.code) == "string" and result.code or "projection_failed"
                    end
                end
            end
        end
        local report = {}
        for _, key in ipairs(order) do
            local unit = units[key]
            report[key] = { state = unit.state, accepted = unit.accepted, error = unit.error }
        end
        return report
    end

    ctx:provide("session_projection", service)
end }
