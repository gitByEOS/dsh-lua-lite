return { setup = function(ctx)
    ctx:provide("permission_policy", function(request)
        local is_allowed = request.operation == "model" or ((request.operation == "subagent" or request.operation == "send_message") and request.access == "compute")
            or ((request.operation == "preview_text" or request.operation == "read_file" or request.operation == "read_image") and request.access == "read")
            or ((request.operation == "create_file" or request.operation == "edit_file") and request.access == "write")
        return is_allowed and "allow" or "deny"
    end)
end }
