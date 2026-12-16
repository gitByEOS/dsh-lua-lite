local Values = require("cordis.values")
local environment
local host = { null = Values.null, array = Values.array }
function host.await(operation, payload) return environment:await(operation, payload or {}) end
package.preload["bridge.host"] = function() return host end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "错误码不符：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function fixture()
    local state = { serial = 0, events = {}, signals = {} }
    local context = { session = {}, agent = {} }
    function context:provide(name, service) self[name] = service end
    function context.agent:require_agent(id)
        if id ~= "root" and id ~= "other" and id ~= "child" then error({ code = "agent_not_found" }, 0) end
        return { session_id = id, root_session_id = id == "child" and "root" or id, depth = id == "child" and 1 or 0 }
    end
    function context.session.event(turn, kind, fields)
        fields.kind, fields.session_id, fields.turn_id = kind, turn.session_id, turn.turn_id
        state.events[#state.events + 1] = Values.copy(fields, 32)
        return fields
    end
    function state:await(operation, payload)
        if operation == "turn.resource_id" then self.serial = self.serial + 1; return string.format("%032x", self.serial) end
        if operation == "turn.frame" then return end
        if operation == "turn.signal" then self.signals[#self.signals + 1] = payload; return end
        if operation == "turn.wait" then return coroutine.yield("waiting") end
        error("未处理宿主操作：" .. operation)
    end
    environment = state
    require("plugins.questions").setup(context)
    local turn = { session_id = "root", root_session_id = "root", turn_id = "turn", depth = 0, state = "running" }
    return context.questions, state, turn, context
end

local function questions()
    return Values.array({
        { id = "single", prompt = "单选", options = Values.array({ { id = "a", label = "甲" }, { id = "b", label = "乙" } }) },
        { id = "multiple", prompt = "多选", multiple = true,
            options = Values.array({ { id = "a", label = "甲" }, { id = "b", label = "乙" } }) },
        { id = "text", prompt = "填写说明" },
    })
end

local function start(service, turn, id, items)
    local task = coroutine.create(function()
        return service:request(turn, { id = id or "call", arguments = { questions = items or questions() } })
    end)
    local is_success, result = coroutine.resume(task)
    assert(is_success and result == "waiting", tostring(result))
    return task, service:list("root").questions[#service:list("root").questions].request_id
end

local function schema_and_answers()
    local service, state, turn = fixture()
    local task, id = start(service, turn)
    local request = service:get(id)
    assert(request.state == "pending" and request.call_id == "call" and request.root_session_id == "root")
    request.questions[1].prompt = "篡改副本"
    assert(service:get(id).questions[1].prompt == "单选")
    assert(#service:list("other").questions == 0 and #service:list("child").questions == 0)
    for _, answers in ipairs({ {}, { single = "", multiple = { "a" }, text = "说明" },
        { single = "a", multiple = { "a", "a" }, text = "说明" },
        { single = "a", multiple = Values.array(), text = "说明" },
        { single = "a", multiple = { "a" }, text = "" },
        { single = "a", multiple = { "a" }, text = "说明", extra = "越界" },
        { single = { "a" }, multiple = { "a" }, text = "说明" } }) do
        expect_error("invalid_question_answers", function() service:respond(id, answers) end)
        assert(service:get(id).state == "pending")
    end
    local answers = { single = "a", multiple = Values.array({ "b", "a" }), text = "  中文原文\n继续  " }
    assert(service:respond(id, answers) and not service:respond(id, answers))
    answers.text = "污染"
    assert(service:get(id) == host.null and #service:list("root").questions == 0)
    local is_success, result = coroutine.resume(task)
    assert(is_success and coroutine.status(task) == "dead")
    assert(result.state == "succeeded" and result.value.answers.text == "  中文原文\n继续  ")
    assert(state.events[1].kind == "question_requested" and state.events[2].kind == "question_resolved")
    assert(state.events[2].state == "answered" and state.events[2].answers.multiple[1] == "b")
end

local function rejected_schema_and_child()
    local service, state, turn = fixture()
    local invalid = {
        {}, { questions = Values.array() }, { questions = questions(), unknown = true },
        { questions = { { id = "q", prompt = "", unknown = true } } },
        { questions = { { id = "q", prompt = "说明", multiple = true } } },
        { questions = { { id = "q", prompt = "说明", options = Values.array() } } },
        { questions = { { id = "q", prompt = "说明", options = { { id = "a", label = "甲" }, { id = "a", label = "乙" } } } } },
        { questions = { { id = "q", prompt = "说明" }, { id = "q", prompt = "重复" } } },
        { questions = { { id = "q", prompt = "坏\0文本" } } },
        { questions = { { id = "q", prompt = "说明", multiple = "yes" } } },
        { questions = { { id = "q", prompt = "说明", options = { { id = "a", label = "甲", extra = true } } } } },
        { questions = { { id = "q", prompt = "说明", options = { { id = "a", label = string.char(255) } } } } },
        { questions = { { id = "q", prompt = "说明", options = { { id = "a", label = "坏\0标签" } } } } },
        { questions = { { id = "中文标识", prompt = "说明" } } },
        { questions = { { id = "q", prompt = string.rep("x", 16385) } } },
    }
    for _, arguments in ipairs(invalid) do
        expect_error("invalid_question_arguments", function() service:request(turn, { id = "bad", arguments = arguments }) end)
    end
    local child = { session_id = "child", root_session_id = "root", turn_id = "child-turn", depth = 1, state = "running" }
    expect_error("question_root_required", function() service:request(child, { id = "child-call", arguments = { questions = questions() } }) end)
    assert(state.serial == 0 and #state.events == 0)
end

local function expiry_and_independent_calls()
    local service, state, turn = fixture()
    local first, first_id = start(service, turn, "first")
    local second, second_id = start(service, turn, "second")
    assert(first_id ~= second_id)
    assert(service:respond(first_id, { single = "a", multiple = { "a" }, text = "完成首问" }))
    assert(not service:respond(first_id, {}) and service:get(first_id) == host.null)
    assert(service:get(second_id).state == "pending")
    local is_success, result = coroutine.resume(first)
    assert(is_success and result.state == "succeeded")
    service:expire_turn(turn)
    assert(#service:list("root").questions == 0)
    local is_resumed, issue = coroutine.resume(second)
    assert(not is_resumed and issue.code == "turn_cancelled")
    assert(#state.events == 4 and state.events[3].state == "answered" and state.events[4].state == "expired")
    service:expire_turn(turn)
    assert(#state.events == 4 and not service:respond("unknown", {}))
end

local function waiting_failure_cleans_pending()
    local service, state, turn = fixture()
    local previous = state.await
    function state:await(operation, payload)
        if operation == "turn.wait" then error({ code = "background_cancelled" }, 0) end
        return previous(self, operation, payload)
    end
    expect_error("background_cancelled", function()
        service:request(turn, { id = "broken", arguments = { questions = questions() } })
    end)
    assert(#service:list("root").questions == 0 and state.events[2].state == "expired")
end

local function event_failure_still_expires_every_request()
    local service, state, turn, context = fixture()
    local first = start(service, turn, "first")
    local second = start(service, turn, "second")
    local previous = context.session.event
    function context.session.event(owner, kind, fields)
        if kind == "question_resolved" then error({ code = "storage_failed" }, 0) end
        return previous(owner, kind, fields)
    end
    expect_error("storage_failed", function() service:expire_turn(turn) end)
    assert(#service:list("root").questions == 0 and #state.signals == 2)
    local is_success, issue = coroutine.resume(first)
    assert(not is_success and issue.code == "turn_cancelled")
    is_success, issue = coroutine.resume(second)
    assert(not is_success and issue.code == "turn_cancelled")
end

local function custom_text_answers_choice()
    local service, _, turn = fixture()
    local task, id = start(service, turn, "custom")
    local answers = { single = "自己写的", multiple = "两项都不对", text = "补充" }
    assert(service:respond(id, answers))
    local is_success, result = coroutine.resume(task)
    assert(is_success and result.value.answers.single == "自己写的" and result.value.answers.multiple == "两项都不对")
end

schema_and_answers()
custom_text_answers_choice()
rejected_schema_and_child()
expiry_and_independent_calls()
waiting_failure_cleans_pending()
event_failure_still_expires_every_request()
print("问题服务内部测试通过")
