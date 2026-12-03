local host = require("bridge.host")

return { inject = { tools = true, questions = true }, setup = function(ctx)
    local identifier = { type = "string", minLength = 1, maxLength = 128, pattern = "^[A-Za-z0-9_-]+$" }
    local text = { type = "string", minLength = 1, maxLength = 16384 }
    ctx.tools:register(ctx, {
        name = "ask_user", description = "向用户提出单选、多选或文本问题，等待完整回答后继续；问题不会授予工具权限",
        input_schema = { type = "object", additionalProperties = false, required = host.array({ "questions" }),
            properties = { questions = { type = "array", minItems = 1, maxItems = 20, items = {
                type = "object", additionalProperties = false, required = host.array({ "id", "prompt" }),
                properties = { id = identifier, prompt = text, multiple = { type = "boolean" },
                    options = { type = "array", minItems = 1, maxItems = 100, items = {
                        type = "object", additionalProperties = false, required = host.array({ "id", "label" }),
                        properties = { id = identifier, label = text },
                    } },
                },
            } } },
        }, executor = { kind = "lua" },
    }, function(turn, call) return ctx.questions:request(turn, call) end)
end }
