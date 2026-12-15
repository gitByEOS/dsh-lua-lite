local host = require("bridge.host")
local Values = require("cordis.values")

local function fail(code)
    error({ code = code }, 0)
end

local function present(value)
    return value ~= nil and not rawequal(value, host.null)
end

return { inject = { session = true }, setup = function(ctx)
    local agents, trees, service, inbox_listeners, lifecycle_listeners = {}, {}, {}, {}, {}

    function service:watch_inbox(listener)
        inbox_listeners[listener] = true
        return function() inbox_listeners[listener] = nil end
    end

    local function notify_inbox(session_id, notification)
        for listener in pairs(inbox_listeners) do listener(session_id, notification) end
    end

    function service:watch_lifecycle(listener)
        lifecycle_listeners[listener] = true
        return function() lifecycle_listeners[listener] = nil end
    end

    local function notify_lifecycle(edge, session_id)
        local listeners = {}
        for listener in pairs(lifecycle_listeners) do listeners[#listeners + 1] = listener end
        for _, listener in ipairs(listeners) do listener(edge, session_id) end
    end

    function service:get(session_id)
        return agents[session_id]
    end

    function service:restore(session_id)
        if agents[session_id] then return end
        local headers = ctx.session.restore(session_id)
        for _, header in ipairs(headers or {}) do
            local root_id = header.root_session_id
            trees[root_id] = trees[root_id] or { root_session_id = root_id, state = "open", agents = {}, active_subagents = 0 }
            local history = ctx.session.history(header.session_id)
            local latest
            for _, event in ipairs(history.events) do
                if event.kind == "terminal" then
                    latest = { state = event.state, code = event.code, session_id = header.session_id,
                        root_session_id = root_id, turn_id = event.turn_id, text = host.null }
                end
            end
            local agent = { session_id = header.session_id, root_session_id = root_id, depth = header.depth,
                parent_session_id = header.parent_session_id, run_id = header.run_id, latest = latest,
                state = "idle", inbox = ctx.session.pending(header.session_id), turns = history.turns, is_accepted = true }
            agents[header.session_id], trees[root_id].agents[header.session_id] = agent, agent
            notify_lifecycle("restore", header.session_id)
        end
    end

    function service:require_agent(session_id)
        return agents[session_id] or fail("agent_not_found")
    end

    function service:tree(session_id)
        local agent = self:require_agent(session_id)
        return trees[agent.root_session_id]
    end

    function service:admit(identity, session_id, is_continuation)
        local id = present(session_id) and session_id or identity.session_id
        if present(session_id) and not agents[id] then self:restore(id) end
        local agent = agents[id]
        if not agent then
            if present(session_id) then fail("session_not_found") end
            local header = Values.copy(identity, 32)
            header.turn_id, header.root_turn_id = nil, nil
            header.root_session_id = present(identity.root_session_id) and identity.root_session_id or id
            ctx.session.register(header)
            local root_id = present(identity.root_session_id) and identity.root_session_id or id
            local tree = trees[root_id]
            if not tree then
                if (identity.depth or 0) ~= 0 then fail("agent_tree_not_found") end
                tree = { root_session_id = root_id, state = "open", agents = {}, active_subagents = 0 }
                trees[root_id] = tree
            end
            if tree.state ~= "open" then fail("turn_cancelled") end
            agent = { session_id = id, root_session_id = root_id, depth = identity.depth or 0,
                parent_session_id = identity.parent_session_id, run_id = identity.run_id,
                state = "idle", inbox = {}, turns = {} }
            agents[id], tree.agents[id] = agent, agent
            notify_lifecycle("agent/created", id)
        end
        if agent.depth > 0 and present(session_id) and not is_continuation then fail("subagent_not_resumable") end
        if agent.depth > 0 and agent.run_id ~= identity.run_id then fail("invalid_agent_identity") end
        if agent.depth ~= (identity.depth or 0) then fail("invalid_agent_identity") end
        if trees[agent.root_session_id].state ~= "open" then fail("turn_cancelled") end
        if agent.state == "running" or (agent.state == "scheduled" and not is_continuation) then fail("session_busy") end
        agent.state, agent.turn_id = "running", identity.turn_id
        return agent
    end

    function service:bind_turn(agent, turn)
        agent.turns[#agent.turns + 1] = turn
    end

    -- 认领发生在首次宿主让出前，避免多条通知重复启动父轮次
    function service:schedule(agent)
        if agent.state ~= "idle" or #agent.inbox == 0 or self:tree(agent.session_id).state ~= "open" then return false end
        agent.state = "scheduled"
        local is_success, result = pcall(host.await, "turn.agent_wake", { session_id = agent.session_id })
        if not is_success or result.state ~= "accepted" then
            if agent.state == "scheduled" then agent.state = "idle" end
            if not is_success then error(result, 0) end
            return false
        end
        return true
    end

    function service:enqueue(session_id, notification)
        local agent = self:queue(session_id, notification)
        self:schedule(agent)
    end

    function service:pending(session_id)
        return Values.copy(self:require_agent(session_id).inbox, 64)
    end

    function service:take_claim(session_id)
        local agent = self:require_agent(session_id)
        local batch = agent.inbox
        agent.inbox = {}
        return batch
    end

    function service:restore_claim(session_id, batch)
        local agent = self:require_agent(session_id)
        local seen, merged = {}, {}
        local function push(notification)
            local key = notification.source.message_id or notification.source.run_id
            if seen[key] then return end
            seen[key] = true
            merged[#merged + 1] = notification
        end
        for _, notification in ipairs(batch) do push(notification) end
        for _, notification in ipairs(agent.inbox) do push(notification) end
        agent.inbox = merged
    end

    function service:acknowledge(session_id, message_id)
        local inbox = self:require_agent(session_id).inbox
        for index, notification in ipairs(inbox) do
            if (notification.source.message_id or notification.source.run_id) == message_id then
                table.remove(inbox, index)
                return
            end
        end
    end

    function service:attach(session_id, run_id)
        local agent = self:require_agent(session_id)
        if agent.state ~= "idle" then fail("session_busy") end
        agent.run_id = run_id
        return agent
    end

    function service:refresh_inbox(session_id)
        local agent = self:require_agent(session_id)
        agent.inbox = ctx.session.pending(session_id)
        return agent
    end

    function service:register_child(identity)
        local agent = agents[identity.session_id]
        if agent then return self:attach(identity.session_id, identity.run_id) end
        local tree = assert(trees[identity.root_session_id], "子代理缺少所属树")
        agent = { session_id = identity.session_id, root_session_id = identity.root_session_id,
            parent_session_id = identity.parent_session_id, depth = identity.depth, run_id = identity.run_id,
            state = "idle", inbox = ctx.session.pending(identity.session_id), turns = {}, is_accepted = true }
        agents[identity.session_id], tree.agents[identity.session_id] = agent, agent
        notify_lifecycle("agent/created", identity.session_id)
        return agent
    end

    function service:queue(session_id, notification)
        local agent = self:require_agent(session_id)
        local key = notification.source.message_id or notification.source.run_id
        for _, pending in ipairs(agent.inbox) do
            if (pending.source.message_id or pending.source.run_id) == key then return agent end
        end
        agent.inbox[#agent.inbox + 1] = notification
        notify_inbox(session_id, notification)
        return agent
    end

    function service:drop_unclaimed_schedule(session_id)
        local agent = self:require_agent(session_id)
        if agent.state == "scheduled" then agent.state = "idle" end
    end

    function service:continue_input(session_id)
        local agent = self:require_agent(session_id)
        if agent.state ~= "scheduled" or #agent.inbox == 0 then fail("agent_not_scheduled") end
        return agent
    end

    function service:finish(agent, result)
        agent.state, agent.latest = "idle", result
        self:schedule(agent)
    end

    function service:roots()
        local roots = {}
        for _, tree in pairs(trees) do
            if agents[tree.root_session_id].is_accepted then roots[#roots + 1] = tree.root_session_id end
        end
        table.sort(roots)
        return roots
    end

    function service:list(session_id)
        local result = host.array()
        for _, agent in pairs(self:tree(session_id).agents) do
            local descriptor = agent.depth > 0 and ctx.session.descriptor(agent.session_id) or nil
            result[#result + 1] = { session_id = agent.session_id, root_session_id = agent.root_session_id,
                parent_session_id = agent.parent_session_id, run_id = agent.run_id, depth = agent.depth,
                name = descriptor and descriptor.name or "lead", mode = descriptor and descriptor.mode,
                state = agent.state, turn_id = agent.turn_id }
        end
        table.sort(result, function(left, right) return left.session_id < right.session_id end)
        return { agents = result }
    end

    function service:history(session_id)
        local agent = self:require_agent(session_id)
        local history = ctx.session.history(session_id)
        history.root_session_id, history.inbox = agent.root_session_id, host.array(agent.inbox)
        return Values.copy(history, 64)
    end

    ctx:provide("agent", service)
end }
