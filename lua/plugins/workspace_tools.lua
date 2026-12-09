local host = require("bridge.host")

local function declare(ctx, name, description, entry, fields)
    local required, properties = host.array(), {}
    for index, field in ipairs(fields) do
        required[index], properties[field] = field, { type = "string" }
    end
    ctx.tools:register(ctx, {
        name = name, description = description,
        input_schema = { type = "object", properties = properties, required = required, additionalProperties = false },
        executor = { module = "tools.workspace", export = entry },
    })
end

return { inject = { tools = true }, setup = function(ctx)
    declare(ctx, "preview_text", "预览工作区内的普通文本，name 为相对路径", "preview", { "name" })
    declare(ctx, "create_file", "在工作区内新建文本文件，name 为相对路径，不覆盖已有文件，父目录必须已存在", "create", { "name", "text" })
    declare(ctx, "read_file", "完整读取工作区内 UTF-8 文本并返回 sha256，name 为相对路径，最多 256 KiB", "read", { "name" })
    declare(ctx, "read_image", "读取工作区内 JPEG／PNG，返回摘要并将原图交给下一步视觉模型；file_path 为相对路径", "image", { "file_path" })
    declare(ctx, "edit_file", "编辑已有文本：先用 read_file 获取摘要，以 expected_sha256 校验，old_text 必须唯一匹配；不全量替换或覆盖已变化内容", "edit",
        { "name", "old_text", "new_text", "expected_sha256" })
end }
