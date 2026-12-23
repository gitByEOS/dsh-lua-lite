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
    declare(ctx, "create_file", "在工作区内新建文本文件，name 为相对路径，不覆盖已有文件，父目录必须已存在", "create", { "name", "text" })
    declare(ctx, "read_file", "完整读取工作区内 UTF-8 文本并返回 sha256，name 为相对路径，最多 256 KiB", "read", { "name" })
    declare(ctx, "read_image", "读取工作区内 JPEG／PNG，返回摘要并将原图交给下一步视觉模型；file_path 为相对路径", "image", { "file_path" })
    local function declare_search(name, description, entry)
        local required = host.array()
        required[1] = "pattern"
        ctx.tools:register(ctx, {
            name = name, description = description,
            input_schema = {
                type = "object",
                properties = { pattern = { type = "string" }, path = { type = "string" } },
                required = required, additionalProperties = false,
            },
            executor = { module = "tools.workspace", export = entry },
        })
    end
    declare_search("glob", "按相对模式列出工作区内的普通文件。不含斜杠的模式匹配任意深度的文件名，** 跨越目录。pattern 相对 path，path 省略、为 . 或 ./ 时从工作区根开始。不进入隐藏段和符号链接，最多 100 条", "glob")
    declare_search("grep", "在工作区文本中按正则查找，返回路径、行号和该行文本。pattern 最长 128。path 省略、为 . 或 ./ 时从工作区根开始，指向普通文件时只搜这一份。不搜索隐藏段、符号链接和二进制，最多 100 条", "grep")
    declare(ctx, "read_skill", "读取技能正文。name 是目录里的技能名，只读 SKILL.md。先工作区 .dsh/skills，再工作区 .agents/skills，最后用户主目录 ~/.agents/skills", "skill", { "name" })
    declare(ctx, "edit_file", "编辑已有文本：先用 read_file 获取摘要，以 expected_sha256 校验，old_text 必须唯一匹配；不全量替换或覆盖已变化内容", "edit",
        { "name", "old_text", "new_text", "expected_sha256" })
end }
