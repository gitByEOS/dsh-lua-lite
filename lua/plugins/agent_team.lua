local host = require("bridge.host")
local Values = require("cordis.values")

local MAX_SAFE = 9007199254740991
local SUBJECT_LIMIT = 200
local DESCRIPTION_LIMIT = 16384
local STATUSES = { pending = true, in_progress = true, completed = true, deleted = true }

local function fail(code) error({ code = code }, 0) end

local function is_record(value)
    return type(value) == "table" and getmetatable(value) == nil
end

local function copy_list(values)
    local result = host.array()
    for _, value in ipairs(values or {}) do result[#result + 1] = value end
    return result
end

local function reject_unknown(value, allowed)
    if not is_record(value) then fail("TEAM_INVALID_ARGUMENT") end
    for key in pairs(value) do if not allowed[key] then fail("TEAM_INVALID_ARGUMENT") end end
end

local function required_text(value, limit)
    if not Values.is_text(value) or value:find("\0", 1, true) then fail("TEAM_INVALID_ARGUMENT") end
    local text = value:gsub("^%s+", ""):gsub("%s+$", "")
    local length = utf8.len(text)
    if text == "" or length == nil or length > limit then fail("TEAM_INVALID_ARGUMENT") end
    return text
end

local function write_scope(value)
    if not Values.is_text(value) or value:find("\0", 1, true) then fail("TEAM_INVALID_WRITE_SCOPE") end
    local normalized = value:gsub("\\", "/"):gsub("^%./", ""):gsub("/+$", "")
    if normalized == "" or normalized:sub(1, 1) == "/" or normalized:match("^[A-Za-z]:") then
        fail("TEAM_INVALID_WRITE_SCOPE")
    end
    for segment in (normalized .. "/"):gmatch("(.-)/") do
        if segment == "" or segment == "." or segment == ".." then fail("TEAM_INVALID_WRITE_SCOPE") end
    end
    return normalized
end

local function normalize_scopes(values)
    if values == nil then return nil end
    if not is_record(values) then fail("TEAM_INVALID_WRITE_SCOPE") end
    local result, seen = host.array(), {}
    local count, max_index = 0, 0
    for key in pairs(values) do
        if math.type(key) ~= "integer" or key < 1 then fail("TEAM_INVALID_WRITE_SCOPE") end
        count, max_index = count + 1, math.max(max_index, key)
    end
    if count ~= max_index then fail("TEAM_INVALID_WRITE_SCOPE") end
    for _, value in ipairs(values) do
        local scope = write_scope(value)
        if not seen[scope] then
            seen[scope] = true
            result[#result + 1] = scope
        end
    end
    return result
end

local function string_list(values, code)
    if not is_record(values) then fail(code) end
    local count, max_index = 0, 0
    for key in pairs(values) do
        if math.type(key) ~= "integer" or key < 1 then fail(code) end
        count, max_index = count + 1, math.max(max_index, key)
    end
    if count ~= max_index then fail(code) end
    local result = host.array()
    for _, value in ipairs(values) do
        if type(value) ~= "string" or value == "" or not value:match("^task%-[1-9]%d*$") then fail(code) end
        local number = tonumber(value:match("^task%-(%d+)$"))
        if math.type(number) ~= "integer" or number > MAX_SAFE then fail(code) end
        result[#result + 1] = value
    end
    return result
end

local function same_list(left, right)
    if #left ~= #right then return false end
    for index, value in ipairs(left) do if value ~= right[index] then return false end end
    return true
end

local function scopes_overlap(left, right)
    return left == right or left:sub(1, #right + 1) == right .. "/" or right:sub(1, #left + 1) == left .. "/"
end

local function lists_overlap(left, right)
    for _, one in ipairs(left) do
        for _, other in ipairs(right) do if scopes_overlap(one, other) then return true end end
    end
    return false
end

local function durable(spec)
    local task = {
        id = spec.id, revision = spec.revision, subject = spec.subject, description = spec.description,
        status = spec.status, blockedBy = copy_list(spec.blockedBy), writeScopes = copy_list(spec.writeScopes),
    }
    if spec.ownerId ~= nil then
        task.ownerId = spec.ownerId
        if spec.ownerName ~= nil then task.ownerName = spec.ownerName end
    end
    return task
end

-- 环、缺边、重复边都在整张未删除图上判定，不另建图服务。
local function assert_graph(by_id, order, candidate)
    local tasks = {}
    for _, id in ipairs(order) do tasks[id] = by_id[id] end
    tasks[candidate.id] = candidate
    for id, task in pairs(tasks) do
        if task.status ~= "deleted" then
            local seen = {}
            for _, blocker_id in ipairs(task.blockedBy) do
                if blocker_id == id then fail("TEAM_TASK_DEPENDENCY_CYCLE") end
                if seen[blocker_id] then fail("TEAM_INVALID_ARGUMENT") end
                seen[blocker_id] = true
                local blocker = tasks[blocker_id]
                if blocker == nil or blocker.status == "deleted" then fail("TEAM_TASK_NOT_FOUND") end
            end
        end
    end
    local visiting, visited = {}, {}
    local function visit(id)
        if visiting[id] then fail("TEAM_TASK_DEPENDENCY_CYCLE") end
        if visited[id] then return end
        local task = tasks[id]
        if task == nil or task.status == "deleted" then return end
        visiting[id] = true
        for _, blocker_id in ipairs(task.blockedBy) do visit(blocker_id) end
        visiting[id] = nil
        visited[id] = true
    end
    for id, task in pairs(tasks) do if task.status ~= "deleted" then visit(id) end end
end

local function blockers_completed(by_id, task)
    for _, id in ipairs(task.blockedBy) do
        local blocker = by_id[id]
        if blocker == nil or blocker.status ~= "completed" then return false end
    end
    return true
end

local function project(by_id, order, task)
    local warnings, warned = host.array(), {}
    if task.status == "pending" or task.status == "in_progress" then
        for _, id in ipairs(order) do
            local other = by_id[id]
            if other.id ~= task.id and other.status == "in_progress" and not warned[other.id]
                and lists_overlap(task.writeScopes, other.writeScopes) then
                warned[other.id] = true
                warnings[#warnings + 1] = "write scopes overlap with " .. other.id
            end
        end
    end
    local view = {
        id = task.id, revision = task.revision, subject = task.subject, description = task.description,
        status = task.status, blockedBy = copy_list(task.blockedBy), writeScopes = copy_list(task.writeScopes),
        ready = task.status == "pending" and blockers_completed(by_id, task), writeScopeWarnings = warnings,
    }
    if task.ownerId ~= nil then view.owner = task.ownerName or task.ownerId end
    return view
end

local function note_number(state, id)
    local number = tonumber(id:match("^task%-(%d+)$") or "")
    if number == nil or number < 1 then return end
    if number >= MAX_SAFE then state.next_number = MAX_SAFE + 1
    elseif number >= state.next_number then state.next_number = number + 1 end
end

local function active_count(state)
    local count = 0
    for _, id in ipairs(state.order) do
        if state.by_id[id].status ~= "deleted" then count = count + 1 end
    end
    return count
end

local function has_dependent(state, id)
    for _, other_id in ipairs(state.order) do
        local other = state.by_id[other_id]
        if other.status ~= "deleted" and other.id ~= id then
            for _, blocker_id in ipairs(other.blockedBy) do
                if blocker_id == id then return true end
            end
        end
    end
    return false
end

local function read_config(config)
    local max_tasks, default_enabled, force_disabled = 256, true, false
    if config == nil then return max_tasks, default_enabled, force_disabled end
    if not is_record(config) then fail("invalid_team_config") end
    for key in pairs(config) do
        if key ~= "maxTasks" and key ~= "defaultEnabled" and key ~= "forceDisabled" then fail("invalid_team_config") end
    end
    if config.maxTasks ~= nil then
        max_tasks = config.maxTasks
        if math.type(max_tasks) ~= "integer" or max_tasks < 1 or max_tasks > MAX_SAFE then fail("invalid_team_config") end
    end
    if config.defaultEnabled ~= nil then
        if type(config.defaultEnabled) ~= "boolean" then fail("invalid_team_config") end
        default_enabled = config.defaultEnabled
    end
    if config.forceDisabled ~= nil then
        if type(config.forceDisabled) ~= "boolean" then fail("invalid_team_config") end
        force_disabled = config.forceDisabled
    end
    return max_tasks, default_enabled, force_disabled
end

return { inject = { session = true, agent = true }, setup = function(ctx, config)
    local max_tasks, default_enabled, force_disabled = read_config(config)
    local service, queues = {}, {}

    local function replay(root_id)
        local state = { enabled = false, by_id = {}, order = {}, next_number = 1, members = {}, mailbox = {} }
        local events = ctx.session.raw_events(root_id) or {}
        for _, event in ipairs(events) do
            if type(event) == "table" and event.kind == "team/mode" and (event.version == nil or event.version == 2) then
                if type(event.enabled) == "boolean" then state.enabled = event.enabled end
            elseif type(event) == "table" and event.kind == "team/member" and type(event.member) == "table" then
                state.members[#state.members + 1] = {
                    id = event.member.id, name = event.member.name, phase = event.member.phase,
                }
            elseif type(event) == "table" and (event.kind == "team/message/queued" or event.kind == "team/message/delivered") then
                local message = event.message
                state.mailbox[#state.mailbox + 1] = {
                    kind = event.kind, id = type(message) == "table" and message.id or event.messageId,
                    targetId = type(message) == "table" and message.targetId or event.targetId,
                }
            elseif type(event) == "table" and event.kind == "team/task" and (event.version == nil or event.version == 2)
                and type(event.task) == "table" and type(event.task.id) == "string" then
                local task = event.task
                if state.by_id[task.id] == nil then state.order[#state.order + 1] = task.id end
                state.by_id[task.id] = task
                note_number(state, task.id)
            end
        end
        return state
    end

    local function require_member(turn)
        if type(turn) ~= "table" or type(turn.session_id) ~= "string" or turn.session_id == "" then fail("agent_not_found") end
        if turn.state ~= nil and turn.state ~= "running" then fail("turn_cancelled") end
        local agent = ctx.agent:require_agent(turn.session_id)
        if type(agent) ~= "table" or agent.session_id ~= turn.session_id or type(agent.root_session_id) ~= "string" then
            fail("agent_not_found")
        end
        local tree = ctx.agent:tree(agent.session_id)
        if type(tree) ~= "table" or tree.state ~= "open" then fail("turn_cancelled") end
        return agent
    end

    local function is_lead(agent)
        return agent.depth == 0 and agent.session_id == agent.root_session_id
    end

    local function task_visible(root_id, id, revision)
        for _, event in ipairs(ctx.session.raw_events(root_id) or {}) do
            local task = type(event) == "table" and event.kind == "team/task" and event.task or nil
            if type(task) == "table" and task.id == id and task.revision == revision then return true end
        end
        return false
    end

    local function has_mode(root_id)
        for _, event in ipairs(ctx.session.raw_events(root_id) or {}) do
            if type(event) == "table" and event.kind == "team/mode" and type(event.enabled) == "boolean" then
                return true
            end
        end
        return false
    end

    local function mode_visible(root_id, enabled)
        local value = false
        for _, event in ipairs(ctx.session.raw_events(root_id) or {}) do
            if type(event) == "table" and event.kind == "team/mode" and type(event.enabled) == "boolean" then
                value = event.enabled
            end
        end
        return value == enabled
    end

    local function raise_visible(err, visible)
        if not visible then error(err, 0) end
        if type(err) == "table" and err.code == "turn_cancelled" then error(err, 0) end
        fail("TEAM_TASK_PERSISTENCE_UNCONFIRMED")
    end

    local function root_turn(turn, root_id)
        return {
            session_id = root_id, root_session_id = root_id, turn_id = turn.turn_id, depth = 0, state = "running",
            step = turn.step,
        }
    end

    -- 校验通过后才追加。取消或刷盘失败都不能把已经写入根日志的快照撤掉。
    local function commit(turn, root_id, kind, fields, visible)
        if turn.state ~= nil and turn.state ~= "running" then fail("turn_cancelled") end
        host.await("turn.clock")
        if turn.state ~= nil and turn.state ~= "running" then fail("turn_cancelled") end
        local is_success, issue = pcall(function()
            local stored = ctx.session.event(root_turn(turn, root_id), kind, fields)
            host.await("turn.frame", stored)
            if host.await("turn.storage_flush", {}) == false then error({ code = "durability_unconfirmed" }, 0) end
        end)
        if not is_success then raise_visible(issue, visible()) end
    end

    local function transact(root_id, operation)
        local queue = queues[root_id]
        if queue == nil then
            queue = { busy = false, waiters = {} }
            queues[root_id] = queue
        end
        local current = coroutine.running()
        if queue.busy then
            if current == nil then fail("TEAM_INVALID_ARGUMENT") end
            queue.waiters[#queue.waiters + 1] = current
            coroutine.yield("team_wait")
            queue = queues[root_id] or queue
        end
        queue.busy = true
        queues[root_id] = queue
        local is_success, result = pcall(operation)
        queue.busy = false
        local waiter = table.remove(queue.waiters, 1)
        if waiter ~= nil then
            coroutine.resume(waiter)
        elseif #queue.waiters == 0 and queues[root_id] == queue then
            queues[root_id] = nil
        end
        if not is_success then error(result, 0) end
        return result
    end

    local function require_board(state)
        if state.enabled ~= true then fail("permission_denied") end
    end

    local function authorize(agent, task)
        if is_lead(agent) or task.ownerId == agent.session_id then return end
        fail("TEAM_TASK_UNAUTHORIZED")
    end

    local function identity_of(agent)
        if agent.session_id == agent.root_session_id then return agent.session_id, "lead" end
        local descriptor = ctx.session.descriptor(agent.session_id)
        local name = type(descriptor) == "table" and descriptor.name or nil
        if type(name) == "string" and name ~= "" then return agent.session_id, name end
        return agent.session_id, nil
    end

    local function assignee(root, target_id)
        if target_id == root.session_id then return { ownerId = root.session_id, ownerName = "lead" } end
        local agent = ctx.agent:get(target_id)
        local header = ctx.session.header(target_id)
        if type(agent) ~= "table" or type(header) ~= "table" or agent.root_session_id ~= root.session_id
            or header.parent_session_id ~= root.session_id or agent.depth ~= 1 then fail("agent_not_found") end
        local descriptor = ctx.session.descriptor(target_id)
        if type(descriptor) ~= "table" or descriptor.mode ~= "continuable" then fail("subagent_not_resumable") end
        local listed = false
        for _, entry in ipairs(ctx.session.catalog(root.session_id) or {}) do
            if entry.child_session_id == target_id and entry.mode == "continuable" then listed = true end
        end
        if not listed then fail("subagent_not_resumable") end
        local named = type(descriptor.name) == "string" and descriptor.name ~= ""
        return named and { ownerId = target_id, ownerName = descriptor.name } or { ownerId = target_id }
    end

    local function resolve_token(root, token)
        if type(token) ~= "string" or token == "" or token:find("\0", 1, true) then fail("agent_not_found") end
        if token == "lead" or token == root.session_id then return root.session_id end
        for _, entry in ipairs(ctx.session.catalog(root.session_id) or {}) do
            if entry.name == token then return entry.child_session_id end
        end
        if token:find("/", 1, true) then fail("agent_not_found") end
        return token
    end

    local function dependencies(state, values, self_id)
        local seen, result = {}, host.array()
        for _, id in ipairs(values) do
            if id == self_id then fail("TEAM_TASK_DEPENDENCY_CYCLE") end
            if seen[id] then fail("TEAM_INVALID_ARGUMENT") end
            seen[id] = true
            local blocker = state.by_id[id]
            if blocker == nil or blocker.status == "deleted" then fail("TEAM_TASK_NOT_FOUND") end
            result[#result + 1] = id
        end
        return result
    end

    local function bump(task, revision)
        task.revision = revision
        return task
    end

    local function load_current(state, task_id, expected)
        local current = state.by_id[task_id]
        if current == nil then fail("TEAM_TASK_NOT_FOUND") end
        if current.revision ~= expected then fail("TEAM_TASK_STALE_REVISION") end
        if current.status == "deleted" then fail("TEAM_TASK_DELETED") end
        return current
    end

    local actions = {}

    function actions.claim(agent, state, current, request)
        -- 模型按 schema 带上自己的名字。只接受调用者本人，指给别人仍拒绝。
        if request.ownerId ~= nil and request.ownerId ~= agent.session_id then fail("TEAM_INVALID_ARGUMENT") end
        if current.ownerId ~= nil and current.ownerId ~= agent.session_id then fail("TEAM_TASK_ALREADY_CLAIMED") end
        if current.status ~= "pending" or not blockers_completed(state.by_id, current) then fail("TEAM_TASK_BLOCKED") end
        local owner_id, owner_name = identity_of(agent)
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "in_progress", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
            ownerId = owner_id, ownerName = owner_name,
        })
    end

    function actions.release(agent, _, current)
        authorize(agent, current)
        if current.status ~= "in_progress" then fail("TEAM_TASK_INVALID_TRANSITION") end
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "pending", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
        })
    end

    function actions.edit(agent, _, current, request)
        authorize(agent, current)
        if request.subject == nil and request.description == nil and request.writeScopes == nil then
            fail("TEAM_INVALID_ARGUMENT")
        end
        local subject = request.subject or current.subject
        local description = request.description or current.description
        local scopes = request.writeScopes or current.writeScopes
        if subject == current.subject and description == current.description and same_list(scopes, current.writeScopes) then
            fail("TEAM_INVALID_ARGUMENT")
        end
        return durable({
            id = current.id, revision = current.revision, subject = subject, description = description,
            status = current.status, blockedBy = current.blockedBy, writeScopes = scopes,
            ownerId = current.ownerId, ownerName = current.ownerName,
        })
    end

    function actions.set_dependencies(agent, state, current, request)
        authorize(agent, current)
        if request.blockedBy == nil then fail("TEAM_INVALID_ARGUMENT") end
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = current.status, blockedBy = dependencies(state, request.blockedBy, current.id),
            writeScopes = current.writeScopes, ownerId = current.ownerId, ownerName = current.ownerName,
        })
    end

    function actions.complete(agent, _, current)
        authorize(agent, current)
        if current.status ~= "in_progress" then fail("TEAM_TASK_INVALID_TRANSITION") end
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "completed", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
            ownerId = current.ownerId, ownerName = current.ownerName,
        })
    end

    function actions.reopen(agent, _, current)
        authorize(agent, current)
        if current.status ~= "completed" then fail("TEAM_TASK_INVALID_TRANSITION") end
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "pending", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
        })
    end

    function actions.reassign(agent, state, current, request)
        if not is_lead(agent) then fail("permission_denied") end
        if current.status ~= "pending" and current.status ~= "in_progress" then fail("TEAM_TASK_INVALID_TRANSITION") end
        if request.ownerId == nil then
            return durable({
                id = current.id, revision = current.revision, subject = current.subject,
                description = current.description, status = "pending", blockedBy = current.blockedBy,
                writeScopes = current.writeScopes,
            })
        end
        if not blockers_completed(state.by_id, current) then fail("TEAM_TASK_BLOCKED") end
        local owner = assignee(agent, request.ownerId)
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "in_progress", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
            ownerId = owner.ownerId, ownerName = owner.ownerName,
        })
    end

    function actions.delete(agent, state, current)
        authorize(agent, current)
        if has_dependent(state, current.id) then fail("TEAM_TASK_HAS_DEPENDENTS") end
        return durable({
            id = current.id, revision = current.revision, subject = current.subject, description = current.description,
            status = "deleted", blockedBy = current.blockedBy, writeScopes = current.writeScopes,
            ownerId = current.ownerId, ownerName = current.ownerName,
        })
    end

    local function normalize_update(agent, state, arguments)
        reject_unknown(arguments, {
            task_id = true, expected_revision = true, action = true, subject = true, description = true,
            blocked_by = true, write_scopes = true, owner = true,
        })
        local action = arguments.action
        if actions[action] == nil then fail("TEAM_INVALID_ARGUMENT") end
        if type(arguments.task_id) ~= "string" or math.type(arguments.expected_revision) ~= "integer"
            or arguments.expected_revision < 1 then fail("TEAM_INVALID_ARGUMENT") end
        local allowed = { claim = { owner = true }, release = {}, complete = {}, reopen = {}, delete = {},
            edit = { subject = true, description = true, write_scopes = true },
            set_dependencies = { blocked_by = true }, reassign = { owner = true } }
        for _, key in ipairs({ "subject", "description", "blocked_by", "write_scopes", "owner" }) do
            if arguments[key] ~= nil and not allowed[action][key] then fail("TEAM_INVALID_ARGUMENT") end
        end
        local request = {}
        if arguments.subject ~= nil then request.subject = required_text(arguments.subject, SUBJECT_LIMIT) end
        if arguments.description ~= nil then request.description = required_text(arguments.description, DESCRIPTION_LIMIT) end
        if arguments.write_scopes ~= nil then request.writeScopes = normalize_scopes(arguments.write_scopes) end
        if arguments.blocked_by ~= nil then request.blockedBy = string_list(arguments.blocked_by, "TEAM_INVALID_ARGUMENT") end
        if arguments.owner ~= nil then
            request.ownerId = resolve_token(ctx.agent:require_agent(agent.root_session_id), arguments.owner)
        end
        return action, arguments.task_id, arguments.expected_revision, request
    end

    function service:set_enabled(turn, enabled)
        local agent = require_member(turn)
        if not is_lead(agent) then fail("permission_denied") end
        if type(enabled) ~= "boolean" then fail("TEAM_INVALID_ARGUMENT") end
        return transact(agent.session_id, function()
            local state = replay(agent.session_id)
            if state.enabled == enabled then return enabled end
            commit(turn, agent.session_id, "team/mode", { version = 2, teamId = agent.session_id, enabled = enabled },
                function() return mode_visible(agent.session_id, enabled) end)
            return enabled
        end)
    end

    function service:is_enabled(turn)
        if type(turn) ~= "table" or type(turn.session_id) ~= "string" then return false end
        local is_found, agent = pcall(ctx.agent.require_agent, ctx.agent, turn.session_id)
        if not is_found or type(agent) ~= "table" or type(agent.root_session_id) ~= "string" then return false end
        return replay(agent.root_session_id).enabled == true
    end

    function service:create(turn, arguments)
        local agent = require_member(turn)
        reject_unknown(arguments, { subject = true, description = true, blocked_by = true, write_scopes = true })
        local subject = required_text(arguments.subject, SUBJECT_LIMIT)
        local description = required_text(arguments.description, DESCRIPTION_LIMIT)
        local blocked = arguments.blocked_by == nil and host.array() or string_list(arguments.blocked_by, "TEAM_INVALID_ARGUMENT")
        local scopes = arguments.write_scopes == nil and host.array() or normalize_scopes(arguments.write_scopes)
        return transact(agent.root_session_id, function()
            local state = replay(agent.root_session_id)
            require_board(state)
            if active_count(state) >= max_tasks or state.next_number > MAX_SAFE then fail("TEAM_TASK_LIMIT") end
            local id = "task-" .. state.next_number
            if state.by_id[id] ~= nil then fail("TEAM_TASK_LIMIT") end
            local task = durable({
                id = id, revision = 1, subject = subject, description = description, status = "pending",
                blockedBy = dependencies(state, blocked, id), writeScopes = scopes,
            })
            assert_graph(state.by_id, state.order, task)
            commit(turn, agent.root_session_id, "team/task", { version = 2, teamId = agent.root_session_id, task = task },
                function() return task_visible(agent.root_session_id, task.id, task.revision) end)
            local saved = replay(agent.root_session_id)
            return project(saved.by_id, saved.order, saved.by_id[task.id])
        end)
    end

    function service:has_open_task(root_id)
        local state = replay(root_id)
        if state.enabled ~= true then return false end
        for _, id in ipairs(state.order) do
            local task = state.by_id[id]
            if task.status ~= "deleted" and task.status ~= "completed" then return true end
        end
        return false
    end

    function service:get(turn, arguments)
        local agent = require_member(turn)
        reject_unknown(arguments, { task_id = true })
        if type(arguments.task_id) ~= "string" then fail("TEAM_INVALID_ARGUMENT") end
        local state = replay(agent.root_session_id)
        local task = state.by_id[arguments.task_id]
        if task == nil then fail("TEAM_TASK_NOT_FOUND") end
        return project(state.by_id, state.order, task)
    end

    function service:list(turn, arguments)
        local agent = require_member(turn)
        arguments = arguments or {}
        reject_unknown(arguments, { status = true, owner = true, unowned = true, ready = true, cursor = true, limit = true })
        if arguments.status ~= nil and (arguments.status == "deleted" or STATUSES[arguments.status] ~= true) then
            fail("TEAM_INVALID_ARGUMENT")
        end
        if arguments.owner ~= nil and arguments.unowned ~= nil then fail("TEAM_INVALID_ARGUMENT") end
        if arguments.unowned ~= nil and type(arguments.unowned) ~= "boolean" then fail("TEAM_INVALID_ARGUMENT") end
        if arguments.ready ~= nil and type(arguments.ready) ~= "boolean" then fail("TEAM_INVALID_ARGUMENT") end
        local cursor = arguments.cursor == nil and 0 or arguments.cursor
        local limit = arguments.limit == nil and 50 or arguments.limit
        if math.type(cursor) ~= "integer" or cursor < 0 or math.type(limit) ~= "integer" or limit < 1 or limit > 100 then
            fail("TEAM_INVALID_ARGUMENT")
        end
        local state = replay(agent.root_session_id)
        local owner_id = arguments.owner ~= nil and resolve_token(
            ctx.agent:require_agent(agent.root_session_id), arguments.owner) or nil
        local matched = {}
        for _, id in ipairs(state.order) do
            local task = state.by_id[id]
            if task.status ~= "deleted" then
                local view = project(state.by_id, state.order, task)
                local owner_matches = owner_id == nil or task.ownerId == owner_id
                local unowned_matches = arguments.unowned == nil or (task.ownerId == nil) == arguments.unowned
                local status_matches = arguments.status == nil or task.status == arguments.status
                local ready_matches = arguments.ready == nil or view.ready == arguments.ready
                if owner_matches and unowned_matches and status_matches and ready_matches then
                    matched[#matched + 1] = view
                end
            end
        end
        local page = host.array()
        for index = cursor + 1, math.min(#matched, cursor + limit) do page[#page + 1] = matched[index] end
        local result = { tasks = page }
        if cursor + limit < #matched then result.nextCursor = cursor + limit end
        return result
    end

    function service:update(turn, arguments)
        local agent = require_member(turn)
        return transact(agent.root_session_id, function()
            local state = replay(agent.root_session_id)
            require_board(state)
            local action, task_id, expected, request = normalize_update(agent, state, arguments)
            local current = load_current(state, task_id, expected)
            local task = bump(actions[action](agent, state, current, request), current.revision + 1)
            assert_graph(state.by_id, state.order, task)
            commit(turn, agent.root_session_id, "team/task", { version = 2, teamId = agent.root_session_id, task = task },
                function() return task_visible(agent.root_session_id, task.id, task.revision) end)
            local saved = replay(agent.root_session_id)
            return project(saved.by_id, saved.order, saved.by_id[task.id])
        end)
    end

    function service:historical_members(turn)
        local agent = require_member(turn)
        return copy_list(replay(agent.root_session_id).members)
    end

    function service:historical_mailbox(turn)
        local agent = require_member(turn)
        return copy_list(replay(agent.root_session_id).mailbox)
    end

    -- 无已存选择的根在执行准备时初始化，包括旧根；历史明确选择始终优先。
    -- forceDisabled 时已存开启也关掉。
    function service:apply_default(turn)
        if type(turn) ~= "table" then return false end
        local agent = ctx.agent:get(turn.session_id)
        if type(agent) ~= "table" or agent.depth ~= 0 or agent.session_id ~= agent.root_session_id then return false end
        if force_disabled then
            if not service:is_enabled(turn) then return false end
            service:set_enabled(turn, false)
            return false
        end
        if not default_enabled then return false end
        if has_mode(agent.session_id) then return false end
        return service:set_enabled(turn, true)
    end

    ctx:provide("agent_team", service)
end }
