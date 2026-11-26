local function preview(args, api)
    local result = api.await("preview_text", args)
    if result.state == "succeeded" then
        local text = result.value.text
        local boundary = utf8.offset(text, 201)
        if boundary then result.value.text = text:sub(1, boundary - 1) end
    end
    return result
end

local function create(args, api)
    return api.await("create_file", args)
end

local function read(args, api)
    return api.await("read_file", args)
end

local function failed(code)
    return { state = "failed", code = code }
end

local function edit(args, api)
    local old, new, expected = args.old_text, args.new_text, args.expected_sha256
    if type(old) ~= "string" or old == "" or type(new) ~= "string" or type(expected) ~= "string"
        or #expected ~= 64 or expected:find("[^0-9a-f]") then return failed("invalid_tool_arguments") end
    if old == new then return failed("edit_no_change") end
    local result = api.await("read_file", { name = args.name })
    if result.state ~= "succeeded" then return result end
    if result.value.sha256 ~= expected then return failed("file_changed") end
    local text = result.value.text
    local start, stop = text:find(old, 1, true)
    if not start then return failed("edit_not_found") end
    if text:find(old, start + 1, true) then return failed("edit_ambiguous") end
    local updated = text:sub(1, start - 1) .. new .. text:sub(stop + 1)
    return api.await("replace_file", { name = args.name, text = updated, expected_sha256 = expected })
end

local function image(args, api)
    return api.await("read_image", args)
end

return { preview = preview, create = create, read = read, edit = edit, image = image }
