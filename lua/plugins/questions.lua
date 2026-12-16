local host = require("bridge.host")
local Values = require("cordis.values")

local function fail(code) error({ code = code }, 0) end

local function is_table(value, kind)
    if type(value) ~= "table" or getmetatable(value) ~= nil then return false end
    local is_valid, actual = pcall(Values.table_kind, value)
    return is_valid and actual == kind
end

local function is_text(value, maximum)
    return Values.is_text(value) and #value > 0 and #value <= maximum and not value:find("\0", 1, true)
end

local function is_identifier(value)
    return type(value) == "string" and #value <= 128 and value:match("^[A-Za-z0-9_-]+$") ~= nil
end

local function check_fields(value, fields, code)
    if not is_table(value, "record") then fail(code) end
    for key in pairs(value) do if not fields[key] then fail(code) end end
end

local function validate_options(options)
    if not is_table(options, "array") or #options == 0 or #options > 100 then fail("invalid_question_arguments") end
    local seen = {}
    for _, option in ipairs(options) do
        check_fields(option, { id = true, label = true }, "invalid_question_arguments")
        if not is_identifier(option.id) or seen[option.id] or not is_text(option.label, 16384) then
            fail("invalid_question_arguments")
        end
        seen[option.id] = true
    end
end

local function validate_questions(arguments)
    check_fields(arguments, { questions = true }, "invalid_question_arguments")
    local questions, seen = arguments.questions, {}
    if not is_table(questions, "array") or #questions == 0 or #questions > 20 then fail("invalid_question_arguments") end
    for _, question in ipairs(questions) do
        check_fields(question, { id = true, prompt = true, options = true, multiple = true }, "invalid_question_arguments")
        if not is_identifier(question.id) or seen[question.id] or not is_text(question.prompt, 16384)
            or (question.multiple ~= nil and type(question.multiple) ~= "boolean") then fail("invalid_question_arguments") end
        seen[question.id] = true
        if question.options ~= nil then validate_options(question.options)
        elseif question.multiple == true then fail("invalid_question_arguments") end
    end
    return Values.copy(questions, 16)
end

local function validate_answer(question, answer)
    if question.options == nil then return is_text(answer, 65536) end
    local options = {}
    for _, option in ipairs(question.options) do options[option.id] = true end
    if type(answer) == "string" and options[answer] ~= true then return is_text(answer, 65536) end
    if question.multiple ~= true then return type(answer) == "string" and options[answer] == true end
    if not is_table(answer, "array") or #answer == 0 or #answer > #question.options then return false end
    local seen = {}
    for _, id in ipairs(answer) do
        if type(id) ~= "string" or not options[id] or seen[id] then return false end
        seen[id] = true
    end
    return true
end

local function validate_answers(request, answers)
    if not is_table(answers, "record") then fail("invalid_question_answers") end
    local expected, count = {}, 0
    for _, question in ipairs(request.questions) do
        expected[question.id] = true
        if not validate_answer(question, answers[question.id]) then fail("invalid_question_answers") end
    end
    for id in pairs(answers) do
        if not expected[id] then fail("invalid_question_answers") end
        count = count + 1
    end
    if count ~= #request.questions then fail("invalid_question_answers") end
    return Values.copy(answers, 16)
end

return { inject = { session = true, agent = true }, setup = function(ctx)
    local service, pending, sequence = {}, {}, 0

    local function record(turn, kind, fields)
        host.await("turn.frame", ctx.session.event(turn, kind, fields))
    end

    local function resolve(entry, state, answers)
        local request = entry.request
        if request.state ~= "pending" then return false end
        request.state, request.answers, pending[request.request_id] = state, answers, nil
        local is_success, issue = pcall(record, entry.turn, "question_resolved", {
            request_id = request.request_id, call_id = request.call_id, state = state, answers = answers,
        })
        host.await("turn.signal", { turn_id = request.turn_id, is_interrupt = false })
        if not is_success then error(issue, 0) end
        return true
    end

    function service:request(turn, call)
        if turn.depth ~= 0 or turn.session_id ~= turn.root_session_id then fail("question_root_required") end
        if turn.state ~= "running" then fail("turn_cancelled") end
        local questions = validate_questions(call.arguments)
        local id = "question-" .. host.await("turn.resource_id")
        if turn.state ~= "running" then fail("turn_cancelled") end
        sequence = sequence + 1
        local request = { request_id = id, session_id = turn.session_id, root_session_id = turn.root_session_id,
            turn_id = turn.turn_id, call_id = call.id, state = "pending", questions = questions }
        local entry = { request = request, turn = turn, order = sequence }
        pending[id] = entry
        local is_success, issue = pcall(function()
            record(turn, "question_requested", Values.copy(request, 24))
            while request.state == "pending" and turn.state == "running" do host.await("turn.wait") end
        end)
        if request.state == "pending" then
            local is_clean, cleanup = pcall(resolve, entry, "expired")
            if is_success and not is_clean then error(cleanup, 0) end
        end
        if not is_success then error(issue, 0) end
        if request.state ~= "answered" then fail("turn_cancelled") end
        return { state = "succeeded", value = { request_id = id, answers = Values.copy(request.answers, 16) } }
    end

    function service:list(session_id)
        local owner = ctx.agent:require_agent(session_id)
        local entries, requests = {}, host.array()
        if owner.depth ~= 0 then return { questions = requests } end
        for _, entry in pairs(pending) do
            if entry.request.session_id == session_id then entries[#entries + 1] = entry end
        end
        table.sort(entries, function(left, right) return left.order < right.order end)
        for _, entry in ipairs(entries) do requests[#requests + 1] = Values.copy(entry.request, 24) end
        return { questions = requests }
    end

    function service:get(request_id)
        local entry = pending[request_id]
        return entry and Values.copy(entry.request, 24) or host.null
    end

    function service:dismiss(request_id)
        local entry = pending[request_id]
        if not entry or entry.request.state ~= "pending" then return false end
        return resolve(entry, "expired")
    end

    function service:respond(request_id, answers)
        local entry = pending[request_id]
        if not entry then return false end
        local normalized = validate_answers(entry.request, answers)
        if entry.turn.state ~= "running" then resolve(entry, "expired"); return false end
        return resolve(entry, "answered", normalized)
    end

    function service:expire_turn(turn)
        local selected = {}
        for _, entry in pairs(pending) do
            if entry.turn == turn then selected[#selected + 1] = entry end
        end
        local issue
        for _, entry in ipairs(selected) do
            local is_success, result = pcall(resolve, entry, "expired")
            if not is_success and issue == nil then issue = result end
        end
        if issue then error(issue, 0) end
    end
    ctx:provide("questions", service)
end }
