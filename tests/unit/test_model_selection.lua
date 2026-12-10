local Values = require("cordis.values")
local host = { null = Values.null, array = Values.array }
local clock = 0
function host.await(operation)
    if operation == "turn.clock" then
        clock = clock + 1000000
        return { time = "现在", monotonic_ns = clock }
    end
    error("模型选择测试不该调用：" .. operation)
end
package.preload["bridge.host"] = function() return host end

local function storage_fixture()
    local storage = { headers = {}, events = {}, serial = 0 }
    function storage:append_batch(events)
        local stored = Values.copy(events, 64)
        for _, event in ipairs(stored) do
            local log = self.events[event.session_id]
            event.seq = #log + 1
            self.serial = self.serial + 1
            event.event_id, log[#log + 1] = self.serial, event
        end
        return Values.copy(stored, 64)
    end
    function storage:flush() return true end
    local function handle(header)
        return { header = Values.copy(header, 32),
            append = function(_, events) return storage:append_batch(events) end,
            flush = function() return storage:flush() end,
            read = function() return { events = Values.copy(storage.events[header.session_id], 64) } end }
    end
    function storage:create(header)
        self.headers[#self.headers + 1], self.events[header.session_id] = Values.copy(header, 32), {}
        return handle(header)
    end
    function storage:open(session_id)
        for _, header in ipairs(self.headers) do
            if header.session_id == session_id then return handle(header) end
        end
        error("会话不存在")
    end
    function storage:load_tree() return { headers = Values.copy(self.headers, 32) } end
    return storage
end

local function fixture()
    local storage = storage_fixture()
    local context = { session_persistence = storage }
    function context:provide(_, service) self.session = service end
    require("plugins.session").setup(context)
    return context.session, storage
end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code, tostring(issue))
end

local function kinds(events, kind)
    local count = 0
    for _, event in ipairs(events) do if event.kind == kind then count = count + 1 end end
    return count
end

local function test_ac_ui_159()
    local session, storage = fixture()
    session.register({ session_id = "root", root_session_id = "root", depth = 0 })
    local turn = session.admit({ prompt = "继续" }, { session_id = "root", root_session_id = "root", turn_id = "turn", depth = 0 })
    session.begin(turn, { prompt = "继续" }, "project", false)
    session.event(turn, "model_input", { purpose = "conversation",
        _private = { options = { provider = "Responses", model = "gpt-6.1-terra" } } })
    assert(session.model_route("root").model == "gpt-6.1-terra")
    local selected = session.select_model("root", "Responses", "gpt-6.2-astra")
    assert(selected.model == "gpt-6.2-astra" and selected.provider == "Responses")
    assert(session.model_route("root").model == "gpt-6.2-astra")
    assert(session.last_model("root").model == "gpt-6.1-terra")
    session.select_model("root", "Responses", "gpt-6.2-astra")
    assert(kinds(storage.events.root, "model/selection") == 1)
    assert(session.append_model_notice(turn, session.last_model("root"), session.model_route("root")))
    local text = session.model_input(turn).messages[#session.model_input(turn).messages].text
    assert(text:find("gpt-6.1-terra", 1, true) and text:find("gpt-6.2-astra", 1, true))
    assert(text:find("model changed", 1, true))
    assert(not session.append_model_notice(turn, session.last_model("root"), session.model_route("root")))
    assert(kinds(storage.events.root, "model/notice") == 1)
    session.event(turn, "model_input", { purpose = "conversation", provider = "Responses", model = "gpt-6.2-astra" })
    local before = #session.model_input(turn).messages
    session.select_model("root", "Responses", "gpt-6.2-astra", "high")
    assert(session.model_route("root").reasoning_effort == "high")
    assert(session.model_route("root").model == "gpt-6.2-astra")
    assert(#session.model_input(turn).messages == before)
    session.register({ session_id = "child", root_session_id = "root", depth = 1 })
    expect_error("subagent_not_resumable", function() session.select_model("child", "Responses", "other") end)
end

test_ac_ui_159()
print("会话模型选择单测通过")
