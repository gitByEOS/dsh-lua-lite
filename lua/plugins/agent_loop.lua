local host = require("bridge.host")
local Batch = require("plugins.tool_batch")
local Surface = require("plugins.session_surface")

local function fail(code)
    error({ code = code }, 0)
end

local function emit(frame)
    host.await("turn.frame", frame)
end

local function is_text(value)
    return type(value) == "string" and value ~= "" and utf8.len(value) ~= nil
end

return {
    inject = { session = true, session_persistence = true, agent = true, subagent = true,
        llm = true, permission_policy = true, tools = true, compaction = true, jobs = false, questions = false,
        goal_round_driver = false, tool_agent_team = false, agent_team = false },
    setup = function(ctx)
        local session, model, policy = ctx.session, ctx.llm, ctx.permission_policy
        assert(type(session) == "table" and type(model) == "function" and type(policy) == "function",
            "轮次缺少有效提供方")
        local active, approvals = {}, {}
        local approval_sequence = 0
        local is_accepting = true

        local function record(turn, kind, fields)
            local event = session.event(turn, kind, fields)
            emit(event)
            return event
        end

        local function check_running(turn)
            if turn.state == "cancelling" then fail("turn_cancelled") end
        end

        local function ask(turn, request)
            approval_sequence = approval_sequence + 1
            local id = turn.turn_id .. ":" .. approval_sequence
            request.request_id, request.state = id, "pending"
            approvals[id], turn.approval = request, request
            record(turn, "approval_requested", { request_id = id, operation = request.operation, call_id = request.call_id })
            while request.state == "pending" do host.await("turn.wait") end
            turn.approval = nil
            return request.state
        end

        local function authorize(turn, request)
            if turn.state ~= "running" then return false end
            request.session_id, request.turn_id = turn.session_id, turn.turn_id
            request.root_session_id, request.depth, request.run_id = turn.root_session_id, turn.depth, turn.run_id
            local decision = policy(request)
            if turn.state ~= "running" then return false end
            if decision ~= "allow" and decision ~= "deny" and decision ~= "requires_approval" then
                fail("invalid_permission_decision")
            end
            if decision == "requires_approval" and request.operation == "ask_user" then decision = "deny" end
            record(turn, "permission", { operation = request.operation, decision = decision, call_id = request.call_id })
            if decision == "requires_approval" then
                local permission = host.await("turn.permission_options")
                decision = (turn.depth > 0 or permission.approval_policy == "never") and "deny" or ask(turn, request)
            end
            return decision == "allow"
        end

        local function issue_code(issue)
            return type(issue) == "table" and is_text(issue.code) and issue.code or "turn_failed"
        end

        local function bind_session_model(turn, input)
            local route = session.next_model(turn.session_id)
            if type(route) ~= "table" or rawequal(route, host.null) then return end
            if input.purpose ~= "compaction" then
                local last = session.last_model(turn.session_id)
                if type(last) == "table" and not rawequal(last, host.null)
                    and (last.provider ~= route.provider or last.model ~= route.model)
                    and session.append_model_notice(turn, last, route) then
                    input.messages = session.model_input(turn).messages
                end
            end
            input.provider, input.model, input.session_route = route.provider, route.model, true
            if is_text(route.reasoning_effort) then input.reasoning_effort = route.reasoning_effort end
        end

        local function request_model(turn, input, attempt)
            if not authorize(turn, { operation = "model" }) then
                check_running(turn)
                fail("permission_denied")
            end
            if is_text(turn.provider) then input.provider = turn.provider end
            if is_text(turn.model) then input.model = turn.model end
            if is_text(turn.reasoning_effort) then input.reasoning_effort = turn.reasoning_effort end
            bind_session_model(turn, input)
            local options = host.await("turn.model_options")
            local fields = {
                messages = Surface.public_messages(input.messages), tools = input.tools,
                max_context = input.max_context, max_output_tokens = input.max_output_tokens,
                purpose = input.purpose, compaction_id = input.compaction_id,
                source_event_seqs = host.array({ turn.step_start_seq }),
                _private = { request = input, options = options },
            }
            if input.session_route == true then
                fields.provider, fields.model = input.provider, input.model
                if is_text(input.reasoning_effort) then fields.reasoning_effort = input.reasoning_effort end
            end
            attempt.input_seq = record(turn, "model_input", fields).seq
            ctx.session_persistence:flush()
            check_running(turn)
            local response = model(input, function(preview)
                check_running(turn)
                local channel, text = "answer", preview
                if type(preview) == "table" then
                    if preview.channel ~= "thinking" or not is_text(preview.text) then fail("invalid_model_response") end
                    channel, text = "thinking", preview.text
                elseif not is_text(preview) then fail("invalid_model_response") end
                if input.purpose == "compaction" then return end
                turn.preview_revision = (turn.preview_revision or 0) + 1
                local stream_id = turn.step == 1 and turn.turn_id or (turn.turn_id .. ":" .. turn.step)
                if channel == "thinking" then stream_id = stream_id .. ":thinking" end
                emit({ kind = "preview", channel = channel, stream_id = stream_id, revision = turn.preview_revision,
                    session_id = turn.session_id, root_session_id = turn.root_session_id,
                    turn_id = turn.turn_id, text = text })
            end)
            if not is_text(response) and (type(response) ~= "table" or type(response.text) ~= "string"
                or type(response.calls) ~= "table") then fail("invalid_model_response") end
            return response
        end

        local function invoke_model(turn, input)
            local attempt = {}
            local is_success, response = pcall(request_model, turn, input, attempt)
            local is_closed, measured = pcall(host.await, "turn.model_close")
            local timing = is_closed and session.timing(turn, measured) or nil
            if not is_success or not is_closed or turn.state == "cancelling" then
                local code = turn.state == "cancelling" and "turn_cancelled" or issue_code(is_success and measured or response)
                if code == "turn_interrupted" then turn.state, code = "cancelling", "turn_cancelled" end
                if attempt.input_seq ~= nil then
                    record(turn, "model_output", { state = turn.state == "cancelling" and "cancelled" or "failed",
                        code = code, timing = timing, output_kind = "failure", purpose = input.purpose,
                        compaction_id = input.compaction_id, source_event_seqs = host.array({ attempt.input_seq }) })
                end
                error({ code = code, model_input_seq = attempt.input_seq }, 0)
            end
            local ids = host.array()
            if type(response) == "table" and type(response.calls) == "table" then
                for _, call in ipairs(response.calls) do ids[#ids + 1] = call.id end
            end
            local output = record(turn, "model_output", { state = "succeeded",
                output_kind = (is_text(response) or #response.calls == 0) and "text" or "tool_calls", call_ids = ids,
                purpose = input.purpose, compaction_id = input.compaction_id,
                timing = timing, source_event_seqs = host.array({ attempt.input_seq }),
                usage = type(response) == "table" and response.usage or nil,
                cache_identity = type(response) == "table" and response.cache_identity or nil,
                finish = type(response) == "table" and response.finish or nil,
                _private = { response = response } })
            if input.purpose == "conversation" then
                turn.model_input_seq, turn.model_output_seq = attempt.input_seq, output.seq
            end
            if type(response) == "table" then
                if response.finish ~= nil and input.purpose == "conversation" then
                    turn.finish_kind = response.finish
                end
                if #response.calls == 0 then return response.text end
            end
            return response
        end

        local function reminder(text)
            if type(text) ~= "string" or text == "" then return nil end
            local body = text:gsub("</system%-reminder>", "<\\/system-reminder>")
            return "<system-reminder>\n" .. body .. "\n</system-reminder>"
        end

        local function place_policy(messages, segments)
            local placed = host.array()
            for _, text in ipairs(segments) do
                local framed = reminder(text)
                if framed then placed[#placed + 1] = { role = "system", text = framed } end
            end
            for _, message in ipairs(messages) do placed[#placed + 1] = message end
            return placed
        end

        local function model_step(turn, tools, segments)
            local function ordinary()
                local input = session.model_input(turn)
                input.max_context, input.purpose = turn.max_context, "conversation"
                input.messages = place_policy(input.messages, segments)
                if #tools > 0 then input.tools = tools end
                return invoke_model(turn, input)
            end
            local is_success, response = pcall(ordinary)
            if is_success then return response end
            if issue_code(response) ~= "context_window_exceeded" then error(response, 0) end
            local status = ctx.compaction:recover(turn, response, {
                invoke = function(input) return invoke_model(turn, input) end,
                record = function(kind, fields) return record(turn, kind, fields) end,
                publish = emit, check_running = function() check_running(turn) end,
            })
            if status ~= "replaced" then error(response, 0) end
            ctx.session_persistence:flush()
            check_running(turn)
            return ordinary()
        end

        local function end_step(turn, state, code)
            if turn.step_start_seq == nil then return end
            record(turn, "step_end", { state = state, code = code,
                source_event_seqs = host.array({ turn.step_start_seq }) })
            turn.step_start_seq, turn.model_input_seq, turn.model_output_seq = nil, nil, nil
        end

        local function accept_inbox(turn, batch)
            for index, notification in ipairs(batch) do
                if ctx.goal_round_driver and ctx.goal_round_driver:on_enter_step(turn.session_id, notification) then
                    local source = notification.source
                    if type(source) == "table" then
                        turn.input_source = "goal"
                        turn.goal_message_id = source.message_id
                        turn.goal_round = { id = source.goal_id, revision = source.revision, round = source.round }
                    end
                end
                local is_committed, completed, accepted = pcall(session.inbox, turn, notification)
                if not is_committed then
                    local rest = {}
                    for cursor = index, #batch do rest[#rest + 1] = batch[cursor] end
                    ctx.agent:restore_claim(turn.session_id, rest)
                    error(completed, 0)
                end
                ctx.subagent:reset_closing_text(turn.session_id)
                emit(completed)
                if accepted then emit(accepted) end
            end
        end

        local function run_model(turn)
            local registry = ctx.tools
            local limits = host.await("turn.tool_limits")
            local capabilities, seen = host.await("turn.tool_capabilities"), {}
            local file_tools = { read_file = true, read_image = true, glob = true, grep = true,
                create_file = true, edit_file = true, read_skill = true }
            local function access(name)
                if file_tools[name] then return capabilities[name] end
                if name == "bash" then return "execute" end
                return "compute"
            end
            local function visible_tools()
                local team_text = ""
                if ctx.tool_agent_team then
                    local prepared = ctx.tool_agent_team:prepare(turn)
                    if type(prepared) == "table" and type(prepared.policy) == "string" then
                        team_text = prepared.policy
                    end
                end
                local rules = host.await("turn.user_rules")
                local catalog = host.await("turn.skill_catalog")
                local instructions = host.await("turn.agent_instructions")
                local tools = host.array()
                local visible = {}
                for _, descriptor in ipairs(registry:list(ctx)) do
                    if access(descriptor.name) then
                        tools[#tools + 1] = { name = descriptor.name, description = descriptor.description,
                            input_schema = descriptor.input_schema }
                        visible[descriptor.name] = true
                    end
                end
                local guidance = {}
                if visible.read_file then
                    guidance[#guidance + 1] = "阅读文本用 read_file，不要用 bash 的 cat、sed、head 或 tail。"
                end
                if visible.glob then
                    guidance[#guidance + 1] = "查找文件用 glob，不要用 bash 的 find 或 ls。"
                end
                if visible.grep then
                    guidance[#guidance + 1] = "搜索正文用 grep，不要用 bash 的 grep 或 rg。需要上下文时再用 read_file。"
                end
                local segments = { rules, team_text, catalog, instructions, table.concat(guidance, "\n") }
                return tools, segments
            end
            local options = {
                registry = registry, context = ctx, access = access,
                on_call = function() ctx.subagent:reset_closing_text(turn.session_id) end,
                bind_native = function(call)
                    turn.native_calls = turn.native_calls or {}
                    turn.native_calls[call.id] = { state = "pending", call = call }
                end,
                max_parallel_tool_calls = limits.max_parallel_tool_calls,
                record = function(kind, fields) return record(turn, kind, fields) end,
                source_seq = function() return turn.model_output_seq end,
                timing = function(measured) return session.timing(turn, measured) end,
                checkpoint = function() ctx.session_persistence:flush() end,
                is_running = function() return turn.state == "running" end,
                authorize = function(call, access)
                    return authorize(turn, { operation = call.name, access = access, call_id = call.id,
                        arguments = call.arguments })
                end,
            }
            local step, limit = 0, turn.max_steps
            while true do
                check_running(turn)
                local batch = ctx.agent:take_claim(turn.session_id)
                if turn.state ~= "running" then
                    ctx.agent:restore_claim(turn.session_id, batch)
                    check_running(turn)
                end
                step = step + 1
                turn.step, turn.preview_revision = step, 0
                local is_started, started = pcall(function()
                    turn.step_start_seq = record(turn, "step_start", {}).seq
                end)
                if not is_started then
                    ctx.agent:restore_claim(turn.session_id, batch)
                    error(started, 0)
                end
                accept_inbox(turn, batch)
                if ctx.agent_team and ctx.agent_team.apply_default then ctx.agent_team:apply_default(turn) end
                local tools, segments = visible_tools()
                local response = model_step(turn, tools, segments)
                if is_text(response) then
                    end_step(turn, "succeeded")
                    return response
                end
                if type(response) ~= "table" or type(response.text) ~= "string" then fail("invalid_model_response") end
                if type(limit) == "number" and step >= limit then fail("model_step_limit") end
                local calls = Batch.prepare(response.calls, seen, limits.max_batch_tool_calls)
                local results, images = Batch.run(calls, options)
                check_running(turn)
                emit(session.tool_exchange(turn, response.text, calls, results, response.provider_items, images))
                end_step(turn, "succeeded")
            end
        end

        local function settle(turn)
            local is_success, result = pcall(run_model, turn)
            local is_questions_closed, question_cleanup = pcall(function()
                if ctx.questions then ctx.questions:expire_turn(turn) end
            end)
            local is_model_closed, model_cleanup = pcall(host.await, "turn.model_close")
            local is_tools_closed, tool_cleanup = pcall(host.await, "turn.tool_close")
            local is_clean = is_questions_closed and is_model_closed and is_tools_closed
            local state, code, text = "succeeded", nil, nil
            if turn.state == "cancelling" then
                state, code = "cancelled", "turn_cancelled"
            elseif not is_success or not is_clean then
                local issue = result
                if is_success then
                    issue = not is_questions_closed and question_cleanup or not is_model_closed and model_cleanup or tool_cleanup
                end
                local reason = type(issue) == "table" and issue.code
                state, code = "failed", is_text(reason) and reason or "turn_failed"
            else
                text = result
                -- max_tokens / interrupted 截断式完成：turn 正常成功，但带原因码
                if turn.finish_kind ~= nil then code = turn.finish_kind end
            end
            end_step(turn, state, code)
            local terminal, assistant = session.finish(turn, state, code, text)
            active[turn.turn_id] = nil
            if assistant then emit(assistant) end
            emit(terminal)
            return { state = state, code = code or host.null, text = text or host.null,
                session_id = turn.session_id, root_session_id = turn.root_session_id,
                turn_id = turn.turn_id, trace = session.project(turn.events) }
        end

        local function start(input, is_continuation)
            local identity = host.await("turn.identity")
            if type(input) ~= "table" then fail("invalid_turn_input") end
            local existing = is_continuation and ctx.agent:get(input.session_id)
            if existing and ctx.agent:tree(existing.session_id).state ~= "open" then
                return { state = "cancelled", code = "turn_cancelled", text = host.null,
                    session_id = existing.session_id, root_session_id = existing.root_session_id,
                    turn_id = identity.turn_id, trace = host.array() }
            end
            if type(input) ~= "table" or (not is_continuation and not is_text(input.prompt)) then fail("invalid_turn_input") end
            if input.session_id ~= host.null and not is_text(input.session_id) then fail("invalid_turn_input") end
            if not ctx.subagent:admit(identity) then
                local result = { state = "cancelled", code = "turn_cancelled", text = host.null,
                    session_id = identity.session_id, root_session_id = identity.root_session_id,
                    turn_id = identity.turn_id, trace = host.array() }
                return result
            end
            if not is_accepting then fail("application_closed") end
            if input.max_steps ~= nil and input.max_steps ~= host.null
                and (type(input.max_steps) ~= "number" or input.max_steps < 1 or input.max_steps % 1 ~= 0) then
                fail("invalid_max_steps")
            end
            if is_continuation then ctx.agent:continue_input(input.session_id) end
            local agent = ctx.agent:admit(identity, input.session_id, is_continuation)
            identity.root_session_id = agent.root_session_id
            local turn = session.admit(input, identity)
            if ctx.jobs and not is_continuation then ctx.jobs:notify_input(turn.session_id) end
            ctx.agent:bind_turn(agent, turn)
            turn.input_source = is_continuation and "inbox" or "user"
            turn.max_context = input.max_context
            if input.max_steps ~= host.null then turn.max_steps = input.max_steps end
            if is_text(input.provider) and is_text(input.model) then
                turn.provider, turn.model = input.provider, input.model
                if is_text(input.reasoning_effort) then turn.reasoning_effort = input.reasoning_effort end
            end
            active[turn.turn_id] = turn
            local project = ctx.session_persistence:info()
            local is_admitted, initial = pcall(session.begin, turn, input, project.project_id, is_continuation)
            if not is_admitted then
                active[turn.turn_id], agent.state = nil, "idle"
                session.abort_admission(turn)
                error(initial, 0)
            end
            agent.is_accepted = true
            for _, frame in ipairs(initial) do emit(frame) end
            local result = settle(turn)
            result.project_id = project.project_id
            ctx.agent:finish(agent, result)
            if ctx.goal_round_driver then ctx.goal_round_driver:on_idle(agent.session_id) end
            return result
        end

        local function cancel(turn)
            if not turn or turn.state ~= "running" then return false end
            turn.state = "cancelling"
            if ctx.goal_round_driver then
                ctx.goal_round_driver:on_cancel(turn.session_id, {
                    message_id = turn.goal_message_id or "unrelated-turn",
                })
            end
            local is_questions_closed, question_cleanup = pcall(function()
                if ctx.questions then ctx.questions:expire_turn(turn) end
            end)
            if turn.approval and turn.approval.state == "pending" then
                local request = turn.approval
                approvals[request.request_id], request.state = nil, "cancelled"
                record(turn, "approval_resolved", { request_id = request.request_id, decision = "cancelled" })
            end
            host.await("turn.signal", { turn_id = turn.turn_id, is_interrupt = true })
            if not is_questions_closed then error(question_cleanup, 0) end
            return true
        end

        local function stop()
            is_accepting = false
            if ctx.goal_round_driver then ctx.goal_round_driver:on_process_close() end
            local turns = {}
            for _, turn in pairs(active) do turns[#turns + 1] = turn end
            for _, turn in ipairs(turns) do cancel(turn) end
            return true
        end

        local function respond(input)
            if input.decision ~= "allow" and input.decision ~= "deny" then fail("invalid_approval_decision") end
            local request = approvals[input.request_id]
            if not request then return false end
            approvals[input.request_id] = nil
            request.state = input.decision
            record(active[request.turn_id], "approval_resolved", { request_id = input.request_id, decision = request.state })
            host.await("turn.signal", { turn_id = request.turn_id, is_interrupt = false })
            return true
        end

        local function execute_tool(input)
            local identity = host.await("turn.identity")
            local turn = active[identity.turn_id]
            local entry = turn and turn.native_calls and turn.native_calls[input.id]
            if not turn or turn.session_id ~= identity.session_id or not entry or entry.state ~= "pending"
                or entry.call.name ~= input.name then fail("native_tool_not_bound") end
            entry.state = "running"
            if turn.state ~= "running" then return { state = "cancelled", code = "turn_cancelled" } end
            local is_success, result = pcall(ctx.tools.execute, ctx.tools, ctx, turn, entry.call)
            entry.state = "settled"
            if is_success then return result end
            local code = issue_code(result)
            local settled = { state = code == "turn_cancelled" and "cancelled" or "failed", code = code }
            local error_type = type(result) == "table" and result.error_type
            if is_text(error_type) and #error_type <= 128 and error_type:match("^[A-Za-z_][A-Za-z0-9_]*$") then
                settled.error_type = error_type
            end
            return settled
        end

        local controls = {
            interrupt_agent = function(input)
                for _, turn in pairs(active) do
                    if turn.session_id == input.session_id then return cancel(turn) end
                end
                return false
            end,
            cancel_turn = function(input)
                local turn = active[input.turn_id]
                if not turn or turn.session_id ~= input.session_id then return false end
                return cancel(turn)
            end,
            get_approval = function(input) return approvals[input.request_id] end,
            respond_approval = respond,
            close_turns = stop,
        }
        ctx:provide("agent_loop", function(operation, input)
            if operation == "start_turn" then return start(input, false) end
            if operation == "continue_agent" then return start(input, true) end
            if operation == "execute_tool" then return execute_tool(input) end
            if operation == "complete_child" then
                local identity = host.await("turn.identity")
                if identity.run_id ~= input.run_id then fail("invalid_child_identity") end
                return ctx.subagent:complete(input.run_id, input.result)
            end
            local control = controls[operation]
            if not control then fail("unknown_application_operation") end
            host.await("turn.control")
            return control(input)
        end)
    end,
}
