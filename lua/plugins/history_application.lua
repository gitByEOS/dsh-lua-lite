return { inject = { session_query = true }, setup = function(ctx)
    ctx:provide("application", function(operation, input)
        local result, is_known = ctx.session_query(operation, input)
        if not is_known then error({ code = "unknown_application_operation" }, 0) end
        return result
    end)
end }
