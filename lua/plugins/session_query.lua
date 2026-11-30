local host = require("bridge.host")

local operations = { list_sessions = true, read_session = true, read_events = true,
    read_tree_events = true, export_transcript = true }

return { setup = function(ctx)
    ctx:provide("session_query", function(operation, input)
        if not operations[operation] then return nil, false end
        if type(input) ~= "table" then error({ code = "invalid_application_input" }, 0) end
        return host.await("turn.storage_query", { operation = operation, payload = input }), true
    end)
end }
