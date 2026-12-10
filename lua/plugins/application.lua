local host = require("bridge.host")
local Values = require("cordis.values")

local function fail(code)
    error({ code = code }, 0)
end

return {
    inject = { agent_loop = true, agent = true, subagent = true, session = true, session_query = true, session_persistence = true, jobs = false, questions = false },
    setup = function(ctx)
        assert(type(ctx.agent_loop) == "function", "缺少轮次提供方")

        local function root(session_id)
            local agent = ctx.agent:require_agent(session_id)
            if agent.depth ~= 0 then fail("root_agent_required") end
            return agent
        end

        local function wait(session_id)
            local agent = root(session_id)
            repeat
                host.await("turn.tree_wait", { session_id = session_id })
            until host.await("turn.tree_state", { session_id = session_id }).is_settled
                and agent.state == "idle" and ctx.subagent:is_settled(session_id)
            return agent.latest and Values.copy(agent.latest, 64) or host.null
        end

        local function stop_tree(session_id)
            root(session_id)
            local children = ctx.subagent:stop(session_id)
            ctx.agent_loop("interrupt_agent", { session_id = session_id })
            host.await("turn.stop_driver", { session_id = session_id })
            for _, child_id in ipairs(children) do
                ctx.agent_loop("interrupt_agent", { session_id = child_id })
                host.await("turn.stop_driver", { session_id = child_id })
            end
            if ctx.jobs then ctx.jobs:close_tree(session_id, "tree_drained") end
            wait(session_id)
            return true
        end

        local function follow(operation, input)
            local session_id = operation == "read_events" and input.session_id or input.root_session_id
            local agent = ctx.agent:require_agent(session_id)
            local project = ctx.session_persistence:info()
            local payload = Values.copy(input, 16)
            payload.project_id = project.project_id
            repeat
                local generation = host.await("turn.storage_generation", {})
                local page = ctx.session_query(operation, payload)
                if #page.events > 0 or host.await("turn.tree_state", { session_id = agent.root_session_id }).is_settled then
                    return page
                end
                host.await("turn.storage_wait", { generation = generation })
            until false
        end

        local function require_jobs()
            return ctx.jobs or fail("jobs_unavailable")
        end

        local function dispose_session(session_id)
            local agent = ctx.agent:require_agent(session_id)
            if agent.depth == 0 then
                stop_tree(session_id)
            else
                ctx.subagent:dispose_owner(session_id)
                ctx.agent_loop("interrupt_agent", { session_id = session_id })
                host.await("turn.stop_driver", { session_id = session_id })
                if ctx.jobs then ctx.jobs:close_owner(session_id, "owner_disposed") end
                host.await("turn.owner_wait", { session_id = session_id })
            end
            host.await("turn.shell_dispose", { owner = session_id })
            return true
        end

        local function job_arguments(input)
            local arguments = Values.copy(input, 16)
            arguments.session_id = nil
            return arguments
        end

        local function question_service()
            return ctx.questions or fail("questions_unavailable")
        end

        local function question_arguments(input, fields)
            for key in pairs(input) do if not fields[key] then fail("invalid_application_input") end end
            if type(input.request_id) ~= "string" or input.request_id == "" then fail("invalid_application_input") end
        end

        local routes = {
            list_questions = function(input)
                for key in pairs(input) do if key ~= "session_id" then fail("invalid_application_input") end end
                return question_service():list(input.session_id)
            end,
            get_question = function(input)
                question_arguments(input, { request_id = true })
                return question_service():get(input.request_id)
            end,
            respond_question = function(input)
                question_arguments(input, { request_id = true, answers = true })
                return question_service():respond(input.request_id, input.answers)
            end,
            dismiss_question = function(input)
                question_arguments(input, { request_id = true })
                return question_service():dismiss(input.request_id)
            end,
            permission_options = function() return host.await("turn.host_permission_options") end,
            job_list = function(input)
                ctx.agent:require_agent(input.session_id)
                return require_jobs():list(input.session_id)
            end,
            job_output = function(input)
                ctx.agent:require_agent(input.session_id)
                return require_jobs():output(input.session_id, job_arguments(input))
            end,
            job_kill = function(input)
                ctx.agent:require_agent(input.session_id)
                return require_jobs():kill(input.session_id, job_arguments(input))
            end,
            job_observe = function(input)
                ctx.agent:require_agent(input.session_id)
                return require_jobs():observe(input.session_id, job_arguments(input))
            end,
            dispose_session = function(input) return dispose_session(input.session_id) end,
            wait = function(input) return wait(input.session_id) end,
            observe = function(input)
                ctx.agent:require_agent(input.session_id)
                return host.await("turn.tree_observe", input)
            end,
            follow_events = function(input) return follow("read_events", input) end,
            follow_tree_events = function(input) return follow("read_tree_events", input) end,
            list_agents = function(input) return ctx.agent:list(input.session_id) end,
            agent_history = function(input) return ctx.agent:history(input.session_id) end,
            get_delegation = function(input) return ctx.subagent:get(input) end,
            send_message = function(input)
                for key in pairs(input) do
                    if key ~= "session_id" and key ~= "agent" and key ~= "message" then fail("invalid_application_input") end
                end
                local sender = ctx.agent:require_agent(input.session_id)
                return ctx.subagent:send_message(sender, { agent = input.agent, message = input.message })
            end,
            resume_session = function(input)
                ctx.agent:restore(input.session_id)
                return ctx.agent:list(input.session_id)
            end,
            model_selection = function(input)
                for key in pairs(input) do if key ~= "session_id" then fail("invalid_application_input") end end
                ctx.agent:restore(input.session_id)
                return ctx.session.model_route(input.session_id)
            end,
            select_model = function(input)
                for key in pairs(input) do
                    if key ~= "session_id" and key ~= "provider" and key ~= "model" and key ~= "reasoning_effort" then
                        fail("invalid_application_input")
                    end
                end
                ctx.agent:restore(input.session_id)
                return ctx.session.select_model(input.session_id, input.provider, input.model, input.reasoning_effort)
            end,
            interrupt_agent = function(input)
                ctx.agent:require_agent(input.session_id)
                return ctx.agent_loop("interrupt_agent", input)
            end,
            stop_tree = function(input) return stop_tree(input.session_id) end,
            stop_descendants = function(input)
                ctx.agent:require_agent(input.session_id)
                local selected, creating_calls = ctx.subagent:stop(input.session_id, input.turn_id)
                for _, child_id in ipairs(selected) do
                    ctx.agent_loop("interrupt_agent", { session_id = child_id })
                    host.await("turn.stop_driver", { session_id = child_id })
                end
                host.await("turn.child_wait", { parent_session_id = input.session_id,
                    parent_turn_id = input.turn_id, call_ids = creating_calls })
                return true
            end,
            close_turns = function()
                for _, session_id in ipairs(ctx.agent:roots()) do ctx.subagent:stop(session_id) end
                ctx.agent_loop("close_turns", {})
                if ctx.jobs then ctx.jobs:close_all("application_closed") end
                for _, session_id in ipairs(ctx.agent:roots()) do stop_tree(session_id) end
                return true
            end,
        }
        ctx:provide("application", function(operation, input)
            if operation == "drive_job" or operation == "job_append" then
                local identity = host.await("turn.background_identity")
                if type(input) ~= "table" or identity.job_id ~= input.job_id then fail("invalid_background_identity") end
                if operation == "drive_job" then return require_jobs():drive(input.job_id) end
                return require_jobs():append(input.job_id, input.channel, input.text)
            end
            if operation == "project_info" then return ctx.session_persistence:info() end
            local queried, is_query = ctx.session_query(operation, input)
            if is_query then return queried end
            local route = routes[operation]
            if not route then return ctx.agent_loop(operation, input) end
            host.await("turn.control")
            input = input or {}
            if type(input) ~= "table" then fail("invalid_application_input") end
            if operation == "follow_tree_events" and (type(input.root_session_id) ~= "string" or input.root_session_id == "") then
                fail("invalid_application_input")
            end
            if operation ~= "close_turns" and operation ~= "get_delegation" and operation ~= "follow_tree_events"
                and operation ~= "permission_options" and operation ~= "get_question" and operation ~= "respond_question"
                and operation ~= "dismiss_question"
                and (type(input.session_id) ~= "string" or input.session_id == "") then
                fail("invalid_application_input")
            end
            if operation == "stop_descendants" and (type(input.turn_id) ~= "string" or input.turn_id == "") then
                fail("invalid_application_input")
            end
            return route(input)
        end)
        ctx:provide("turn_backend", true)
    end,
}
