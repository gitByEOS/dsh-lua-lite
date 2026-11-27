local host = require("bridge.host")
local Batch = require("plugins.tool_batch")

local function fail(code)
    error({ code = code }, 0)
end

local function emit(frame)
    host.await("turn.frame", frame)
end

local function is_text(value)
    return type(value) == "string" and value ~= "" and utf8.len(value) ~= nil
end

local function image_summaries(images)
    if images == nil then return nil end
    local summaries = host.array()
    for index, image in ipairs(images) do
        summaries[index] = { media_type = image.media_type, size_bytes = image.size_bytes, sha256 = image.sha256 }
    end
    return summaries
end

return {
    inject = { session = true, llm = true, permission_policy = true, tools = true },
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
            local decision = policy(request)
            if turn.state ~= "running" then return false end
            if decision ~= "allow" and decision ~= "deny" and decision ~= "requires_approval" then
                fail("invalid_permission_decision")
            end
            record(turn, "permission", { operation = request.operation, decision = decision, call_id = request.call_id })
            if decision == "requires_approval" then decision = ask(turn, request) end
            return decision == "allow"
        end

        local function request_model(turn, tools, step)
            if not authorize(turn, { operation = "model" }) then
                check_running(turn)
                fail("permission_denied")
            end
            local input = session.model_input(turn)
            input.max_context = turn.max_context
            if #tools > 0 then input.tools = tools end
            local public_messages = host.array()
            for index, message in ipairs(input.messages) do
                public_messages[index] = { role = message.role, text = message.text,
                    tool_calls = message.tool_calls, tool_call_id = message.tool_call_id, result = message.result,
                    images = image_summaries(message.images) }
            end
            local input_event = record(turn, "model_input", { messages = public_messages, tools = input.tools,
                max_context = input.max_context, source_event_seqs = host.array({ turn.step_start_seq }) })
            turn.model_input_seq = input_event.seq
            local revision = 0
            local stream_id = step == 1 and turn.turn_id or (turn.turn_id .. ":" .. step)
            local response = model(input, function(preview)
                check_running(turn)
                if not is_text(preview) then fail("invalid_model_response") end
                revision = revision + 1
                emit({ kind = "preview", stream_id = stream_id, revision = revision,
                    session_id = turn.session_id, turn_id = turn.turn_id, text = preview })
            end)
            if not is_text(response) and (type(response) ~= "table" or type(response.text) ~= "string"
                or type(response.calls) ~= "table") then fail("invalid_model_response") end
            return response
        end

        local function issue_code(issue)
            return type(issue) == "table" and is_text(issue.code) and issue.code or "turn_failed"
        end

        local function model_step(turn, tools, step)
            local is_success, response = pcall(request_model, turn, tools, step)
            local is_closed, measured = pcall(host.await, "turn.model_close")
            local timing = is_closed and session.timing(turn, measured) or nil
            turn.model_output_seq = nil
            if not is_success or not is_closed or turn.state == "cancelling" then
                local code = turn.state == "cancelling" and "turn_cancelled" or issue_code(is_success and measured or response)
                local fields = { state = turn.state == "cancelling" and "cancelled" or "failed", code = code, timing = timing }
                if turn.model_input_seq ~= nil then
                    fields.source_event_seqs = host.array({ turn.model_input_seq })
                    fields.output_kind = "failure"
                    turn.model_output_seq = record(turn, "model_output", fields).seq
                end
                error({ code = code }, 0)
            end
            local kind = is_text(response) and "text" or "tool_calls"
            local ids = host.array()
            if type(response) == "table" and type(response.calls) == "table" then
                for _, call in ipairs(response.calls) do ids[#ids + 1] = call.id end
            end
            turn.model_output_seq = record(turn, "model_output", { state = "succeeded", output_kind = kind,
                call_ids = ids, timing = timing, source_event_seqs = host.array({ turn.model_input_seq }) }).seq
            return response
        end

        local function end_step(turn, state, code)
            if turn.step_start_seq == nil then return end
            record(turn, "step_end", { state = state, code = code,
                source_event_seqs = host.array({ turn.step_start_seq }) })
            turn.step_start_seq, turn.model_input_seq, turn.model_output_seq = nil, nil, nil
        end

        local function run_model(turn)
            local registry = ctx.tools
            local limits = host.await("turn.tool_limits")
            local capabilities, tools, seen = host.await("turn.tool_capabilities"), host.array(), {}
            local file_tools = { preview_text = true, read_file = true, read_image = true, create_file = true, edit_file = true }
            local function access(name)
                if file_tools[name] then return capabilities[name] end
                return "compute"
            end
            for _, descriptor in ipairs(registry:list(ctx)) do
                if access(descriptor.name) then
                    tools[#tools + 1] = { name = descriptor.name, description = descriptor.description,
                        input_schema = descriptor.input_schema }
                end
            end
            local options = {
                registry = registry, context = ctx, access = access,
                max_parallel_tool_calls = limits.max_parallel_tool_calls,
                record = function(kind, fields) return record(turn, kind, fields) end,
                source_seq = function() return turn.model_output_seq end,
                timing = function(measured) return session.timing(turn, measured) end,
                is_running = function() return turn.state == "running" end,
                authorize = function(call, access)
                    return authorize(turn, { operation = call.name, access = access, call_id = call.id,
                        arguments = call.arguments })
                end,
            }
            local step, limit = 0, turn.max_steps
            while true do
                step = step + 1
                turn.step = step
                turn.step_start_seq = record(turn, "step_start", {}).seq
                local response = model_step(turn, tools, step)
                if is_text(response) then
                    end_step(turn, "succeeded")
                    return response
                end
                if type(response) ~= "table" or type(response.text) ~= "string" then fail("invalid_model_response") end
                if type(limit) == "number" and step >= limit then fail("model_step_limit") end
                local calls = Batch.prepare(response.calls, seen, limits.max_batch_tool_calls)
                local results, images = Batch.run(calls, options)
                check_running(turn)
                session.tool_exchange(turn, response.text, calls, results, response.provider_items, images)
                end_step(turn, "succeeded")
            end
        end

        local function settle(turn)
            local is_success, result = pcall(run_model, turn)
            local is_model_closed, model_cleanup = pcall(host.await, "turn.model_close")
            local is_tools_closed, tool_cleanup = pcall(host.await, "turn.tool_close")
            local is_clean = is_model_closed and is_tools_closed
            local state, code, text = "succeeded", nil, nil
            if turn.state == "cancelling" then
                state, code = "cancelled", "turn_cancelled"
            elseif not is_success or not is_clean then
                local issue = result
                if is_success then issue = not is_model_closed and model_cleanup or tool_cleanup end
                local reason = type(issue) == "table" and issue.code
                state, code = "failed", is_text(reason) and reason or "turn_failed"
            else
                text = result
            end
            end_step(turn, state, code)
            local terminal, assistant = session.finish(turn, state, code, text)
            active[turn.turn_id] = nil
            if assistant then emit(assistant) end
            emit(terminal)
            return { state = state, code = code or host.null, text = text or host.null,
                session_id = turn.session_id, turn_id = turn.turn_id, trace = session.project(turn.events) }
        end

        local function start(input)
            local identity = host.await("turn.identity")
            if not is_accepting then fail("application_closed") end
            if type(input) ~= "table" or not is_text(input.prompt) then fail("invalid_turn_input") end
            if input.session_id ~= host.null and not is_text(input.session_id) then fail("invalid_turn_input") end
            local turn = session.admit(input, identity)
            turn.max_context = input.max_context
            if input.max_steps ~= nil and input.max_steps ~= host.null then
                if type(input.max_steps) ~= "number" or input.max_steps < 1 or input.max_steps % 1 ~= 0 then
                    fail("invalid_max_steps")
                end
                turn.max_steps = input.max_steps
            end
            active[turn.turn_id] = turn
            record(turn, "accepted", {})
            record(turn, "input", { text = input.prompt, images = image_summaries(input.images) })
            return settle(turn)
        end

        local function cancel(turn)
            if not turn or turn.state ~= "running" then return false end
            turn.state = "cancelling"
            if turn.approval and turn.approval.state == "pending" then
                local request = turn.approval
                approvals[request.request_id], request.state = nil, "cancelled"
                record(turn, "approval_resolved", { request_id = request.request_id, decision = "cancelled" })
            end
            host.await("turn.signal", { turn_id = turn.turn_id, is_interrupt = true })
            return true
        end

        local function stop()
            is_accepting = false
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

        local controls = {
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
            if operation == "start_turn" then return start(input) end
            local control = controls[operation]
            if not control then fail("unknown_application_operation") end
            host.await("turn.control")
            return control(input)
        end)
    end,
}
