local access_by_operation = {
    subagent = "compute", send_message = "compute",
    preview_text = "read", read_file = "read", read_image = "read",
    create_file = "write", edit_file = "write", bash = "execute",
    job_output = "compute", job_list = "compute", job_kill = "compute",
}

return { setup = function(ctx)
    ctx:provide("permission_policy", function(request)
        local required_access = access_by_operation[request.operation]
        local is_allowed = request.operation == "model"
            or (required_access ~= nil and request.access == required_access)
        return is_allowed and "allow" or "deny"
    end)
end }
