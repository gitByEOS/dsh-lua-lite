local host = require("bridge.host")
local Values = require("cordis.values")
local Surface = require("plugins.session_surface")
local Ring = require("plugins.job_ring")

local function fail(code) error({ code = code }, 0) end
local function is_text(value) return type(value) == "string" and value:find("%S") and utf8.len(value) ~= nil end
local function is_terminal(job) return job.phase == "settled" or job.phase == "write_failed" end
local function issue_code(issue) return type(issue) == "table" and issue.code or "job_producer_failed" end

local function validate(arguments, allowed)
    if type(arguments) ~= "table" then fail("invalid_job_arguments") end
    for key in pairs(arguments) do if not allowed[key] then fail("invalid_job_arguments") end end
    if not is_text(arguments.job_id) then fail("invalid_job_arguments") end
end

local function synchronous(callback, argument, code)
    local thread = coroutine.create(function() return callback(argument) end)
    local is_success, result = coroutine.resume(thread)
    if coroutine.status(thread) ~= "dead" then coroutine.close(thread); fail(code) end
    if not is_success then error(result, 0) end
    return result
end

local function constructor(definition, job)
    local hooks = synchronous(definition.run, job, "job_constructor_yielded")
    if type(hooks) ~= "table" or type(hooks.cancel) ~= "function" or type(hooks.done) ~= "function" then
        fail("job_invalid_hooks")
    end
    return hooks
end

local function bounded_result(value)
    if type(value) ~= "table" or rawequal(value, host.null) then fail("job_invalid_result") end
    local is_valid, encoded = pcall(Surface.encode, value)
    if not is_valid or #encoded > 16 * 1024 then fail("job_invalid_result") end
    return Values.copy(value, 60)
end

return { inject = { agent = true, session = true, subagent = true }, setup = function(ctx, config)
    config = config or {}
    local maximum, close_timeout = config.max_jobs_per_owner or 10, config.close_timeout_ms or 5000
    assert(math.type(maximum) == "integer" and maximum > 0, "后台任务容量必须为正整数")
    assert(math.type(close_timeout) == "integer" and close_timeout > 0, "后台收口期限必须为正整数")
    local jobs, entries, counts, closed, controllers, messages = {}, {}, {}, {}, {}, {}
    local service, is_closing = {}, false

    local function signal(owner)
        host.await("turn.job_signal", { key = "jobs:" .. owner })
        host.await("turn.job_signal", { key = "jobs:all" })
    end

    local function clock() return host.await("turn.clock") end

    local function owner_agent(owner)
        local agent = ctx.agent:get(owner)
        if not agent then fail("job_owner_not_live") end
        return agent
    end

    local function is_open(owner)
        local agent = ctx.agent:get(owner)
        return not is_closing and not closed[owner] and agent and ctx.agent:tree(owner).state == "open"
    end

    local function lookup(owner, job_id)
        local job = jobs[job_id]
        if not job then fail("job_not_found") end
        if job.owner ~= owner then fail("job_foreign_session") end
        return job
    end

    local function release(job)
        if not entries[job] then return end
        entries[job], counts[job.owner] = nil, counts[job.owner] - 1
    end

    local function fields(job)
        return { job_id = job.job_id, owner = job.owner, kind = job.kind, label = job.label,
            started_at = job.started_at, tool_call = Values.copy(job.tool_call, 32),
            finished_at = job.finished_at, status = job.status, cause = job.cause,
            producer_reported = job.producer_reported, detail = Values.copy(job.detail, 60) }
    end

    local function notification(job, status)
        local labels = { completed = "已完成", failed = "执行失败", killed = "已停止" }
        return { text = "后台任务「" .. job.label .. "」" .. labels[status],
            source = { kind = "job", message_id = "job:" .. job.job_id, job_id = job.job_id,
                status = status, owner_session_id = job.owner } }
    end

    local function settle(job, status, cause, is_reported, detail)
        if job.phase == "settling" or is_terminal(job) then return end
        job.phase = "settling"
        local finished
        local is_stored, result = pcall(function()
            finished = clock().time
            local facts = fields(job)
            facts.status, facts.cause, facts.finished_at = status, cause, finished
            facts.producer_reported, facts.detail = is_reported, detail
            return ctx.session.settle_job(job.turn, facts, notification(job, status))
        end)
        if not is_stored then
            job.phase, job.write_issue = "write_failed", result
            release(job)
            signal(job.owner)
            error(result, 0)
        end
        job.status, job.cause, job.finished_at = status, cause, finished
        job.producer_reported, job.detail, job.phase = is_reported, detail, "settled"
        job.ring:resize(16 * 1024)
        release(job)
        signal(job.owner)
        if is_open(job.owner) then ctx.subagent:notify_job(job.owner, result) end
    end

    local function summary(job)
        return { job_id = job.job_id, kind = job.kind, label = job.label, status = job.status,
            started_at = job.started_at, finished_at = job.finished_at, cause = job.cause,
            producer_reported = job.producer_reported }
    end

    local function read(job, offsets, is_observer)
        local result = summary(job)
        result.stdout = job.ring:read("stdout", offsets.stdout or 0)
        result.stderr = job.ring:read("stderr", offsets.stderr or 0)
        result.is_truncated = result.stdout.is_truncated or result.stderr.is_truncated
        if is_observer then result.log = job.ring:read("log", offsets.log or 0) end
        if job.phase == "settled" and (is_observer or not job.is_result_consumed) then
            result.result = Values.copy(job.detail, 60)
        end
        return result
    end

    function service:register_controller(caller)
        return caller:effect(function()
            controllers[caller] = true
            return function() controllers[caller] = nil end
        end)
    end

    local request_cancel

    function service:start(turn, definition)
        if next(controllers) == nil then fail("job_controller_unavailable") end
        if type(turn) ~= "table" or type(turn.session_id) ~= "string" then fail("job_owner_invalid") end
        local agent = owner_agent(turn.session_id)
        if agent.depth > 0 then
            local descriptor = ctx.session.descriptor(agent.session_id)
            if not descriptor or descriptor.mode ~= "continuable" then fail("job_owner_not_resumable") end
        end
        if not is_open(agent.session_id) then fail("job_owner_closed") end
        if turn.state ~= "running" or agent.state ~= "running" or not is_text(turn.turn_id)
            or agent.turn_id ~= turn.turn_id then fail("job_owner_invalid") end
        if type(definition) ~= "table" or type(definition.kind) ~= "string"
            or not definition.kind:match("^[a-z][a-z0-9-]*$") or #definition.kind > 32
            or not is_text(definition.label) or #definition.label > 256 or type(definition.run) ~= "function" then
            fail("invalid_job_definition")
        end
        if (counts[agent.session_id] or 0) >= maximum then fail("job_limit_reached") end
        local job = { owner = agent.session_id, root = agent.root_session_id, kind = definition.kind,
            label = definition.label, tool_call = Values.copy(definition.tool_call, 32),
            status = "running", phase = "preparing", ring = Ring.new(256 * 1024), cursor = {},
            turn = { session_id = agent.session_id, root_session_id = agent.root_session_id } }
        entries[job], counts[job.owner] = true, (counts[job.owner] or 0) + 1
        local is_started, result = pcall(function()
            local resource = host.await("turn.resource_id", {})
            assert(type(resource) == "string" and #resource == 32 and resource:match("^[0-9a-f]+$"), "无效资源标识")
            job.job_id = job.kind .. "-" .. resource:sub(17)
            if jobs[job.job_id] then fail("job_identity_collision") end
            local producer = { job_id = job.job_id, owner = job.owner,
                append = function(channel, text) return self:append(job.job_id, channel, text) end,
                is_cancelled = function() return job.cancel_cause ~= nil or not is_open(job.owner) end }
            job.producer, job.hooks = producer, constructor(definition, producer)
            job.started_at = clock().time
            if not is_open(job.owner) then fail("job_owner_closed") end
            job.phase = "registering"
            ctx.session.register_job(job.turn, fields(job))
            jobs[job.job_id], job.phase = job, "starting"
            if not is_open(job.owner) then request_cancel(job, closed[job.owner] or "application_closed") end
            local task = host.await("turn.background_start", { operation = "drive_job", payload = { job_id = job.job_id } })
            job.token = task.token
            if job.phase == "starting" then job.phase = "ready" end
            signal(job.owner)
            return { job_id = job.job_id }
        end)
        if is_started then return result end
        if job.token or is_terminal(job) or job.phase == "settling" then error(result, 0) end
        if jobs[job.job_id] then
            settle(job, "failed", "failed", false, { code = issue_code(result) })
        else
            release(job)
            signal(job.owner)
        end
        error(result, 0)
    end

    function service:append(job_id, channel, text)
        local job = jobs[job_id]
        if not job or job.phase == "settling" or job.phase == "reaping" or is_terminal(job) then return false end
        job.ring:append(channel, text)
        signal(job.owner)
        return true
    end

    local function arbitrate(job)
        local outcome = job.producer_result
        if not outcome or job.phase == "reaping" or job.phase == "settling" or is_terminal(job) then return end
        if job.status == "stopping" then
            local code = not outcome.is_success and issue_code(outcome.value) or nil
            local is_failed = job.cancel_issue ~= nil or (code ~= nil and code ~= "background_cancelled")
            if is_failed then closed[job.owner] = job.cancel_cause or "failed" end
            settle(job, is_failed and "failed" or "killed", job.cancel_cause or "killed", not is_failed,
                is_failed and { code = code or "job_cancel_failed" } or { reason = job.reason })
            return
        end
        if not outcome.is_success then
            settle(job, "failed", "failed", true, { code = issue_code(outcome.value) })
            return
        end
        local is_valid, detail = pcall(bounded_result, outcome.value)
        settle(job, is_valid and "completed" or "failed", is_valid and "completed" or "failed", true,
            is_valid and detail or { code = issue_code(detail) })
    end

    function service:drive(job_id)
        local job = jobs[job_id]
        if not job or (job.phase ~= "starting" and job.phase ~= "ready") then return false end
        job.phase = "producer"
        local is_success, value = true, {}
        if job.status ~= "stopping" then is_success, value = pcall(job.hooks.done, job.producer) end
        if is_terminal(job) or job.phase == "settling" or job.phase == "reaping" then return false end
        job.producer_result, job.phase = { is_success = is_success, value = value }, "await_cancel"
        signal(job.owner)
        arbitrate(job)
        return true
    end

    function service:notify_input(owner)
        messages[owner] = (messages[owner] or 0) + 1
        signal(owner)
    end

    function service:list(owner)
        owner_agent(owner)
        local result = host.array()
        for _, job in pairs(jobs) do if job.owner == owner then result[#result + 1] = summary(job) end end
        table.sort(result, function(left, right) return left.job_id < right.job_id end)
        return { jobs = result }
    end

    function service:observe(owner, arguments)
        validate(arguments, { job_id = true, stdout_offset = true, stderr_offset = true, log_offset = true })
        local job = lookup(owner, arguments.job_id)
        local offsets = {}
        for _, channel in ipairs({ "stdout", "stderr", "log" }) do
            local offset = arguments[channel .. "_offset"]
            if offset ~= nil and (math.type(offset) ~= "integer" or offset < 0) then fail("invalid_job_arguments") end
            offsets[channel] = offset
        end
        return read(job, offsets, true)
    end

    function service:output(owner, arguments, turn)
        validate(arguments, { job_id = true, wait_ms = true })
        local job = lookup(owner, arguments.job_id)
        local wait = arguments.wait_ms or 0
        if math.type(wait) ~= "integer" or wait < 0 or wait > 300000 then fail("invalid_job_arguments") end
        local generation = messages[owner] or 0
        local deadline = wait > 0 and clock().monotonic_ns + wait * 1000000
        local function await_output()
            while deadline and not is_terminal(job) and (messages[owner] or 0) == generation do
                if turn and turn.state ~= "running" then break end
                local current = host.await("turn.job_generation", { key = "jobs:" .. owner })
                local remaining = (deadline - clock().monotonic_ns) // 1000000
                if remaining <= 0 then break end
                if not is_terminal(job) and (messages[owner] or 0) == generation then
                    host.await("turn.job_wait", { key = "jobs:" .. owner, generation = current, timeout_ms = remaining })
                end
            end
        end
        await_output()
        local result = read(job, job.cursor, false)
        job.cursor.stdout, job.cursor.stderr = result.stdout.next_offset, result.stderr.next_offset
        if job.phase == "settled" then job.is_result_consumed = true end
        return result
    end

    request_cancel = function(job, cause, reason)
        if is_terminal(job) or job.phase == "settling" or job.status == "stopping" then return end
        job.status, job.cancel_cause, job.reason = "stopping", cause, reason
        local is_cancelled, issue = pcall(synchronous, job.hooks.cancel, job.producer, "job_cancel_yielded")
        if not is_cancelled then job.cancel_issue = issue end
        if job.phase == "producer" and job.token then host.await("turn.background_cancel", { token = job.token }) end
        arbitrate(job)
        signal(job.owner)
    end

    function service:kill(owner, arguments)
        validate(arguments, { job_id = true, reason = true })
        local job = lookup(owner, arguments.job_id)
        if arguments.reason ~= nil and (not is_text(arguments.reason) or #arguments.reason > 4096) then fail("invalid_job_arguments") end
        request_cancel(job, "killed", arguments.reason)
        return { job_id = job.job_id, status = job.status }
    end

    local function selected_entries(selected)
        local result = {}
        for job in pairs(entries) do if selected[job.owner] then result[#result + 1] = job end end
        return result
    end

    local function is_storage(job) return job.phase == "registering" or job.phase == "settling" end

    local function reap(job)
        if job.phase == "preparing" then job.phase = "closed"; release(job); return end
        job.phase = "reaping"
        if job.token then pcall(host.await, "turn.background_cancel", { token = job.token }) end
    end

    local function dispose_shells(selected)
        local is_failed = false
        for owner in pairs(selected) do
            if not pcall(host.await, "turn.shell_dispose", { owner = owner }) then is_failed = true end
        end
        return is_failed
    end

    local function expire(pending, cause)
        local is_failed = false
        for _, job in ipairs(pending) do
            if job.phase == "reaping" then
                pcall(settle, job, "failed", cause, false, { code = "job_cleanup_failed" })
                is_failed = true
            elseif job.phase == "closed" then is_failed = true end
        end
        return is_failed
    end

    local function recover_resources(pending)
        for _, job in ipairs(pending) do
            if entries[job] and not is_storage(job) then reap(job) end
        end
    end

    local function close(selected, cause)
        for owner in pairs(selected) do closed[owner] = cause end
        ctx.subagent:close_job_notifications(selected)
        local deadline = clock().monotonic_ns + close_timeout * 1000000
        local is_failed, is_disposed = false, false
        while #selected_entries(selected) > 0 do
            for _, job in ipairs(selected_entries(selected)) do
                if not is_storage(job) and job.phase ~= "preparing" then request_cancel(job, cause) end
            end
            local pending, current = selected_entries(selected), clock().monotonic_ns
            if current >= deadline then
                recover_resources(pending)
                if not is_disposed then is_failed = dispose_shells(selected) or is_failed; is_disposed = true end
                is_failed = expire(pending, cause) or is_failed
            end
            local generation = host.await("turn.job_generation", { key = "jobs:all" })
            if #selected_entries(selected) > 0 then
                local wait = current < deadline and math.max(1, (deadline - current) // 1000000) or nil
                host.await("turn.job_wait", { key = "jobs:all", generation = generation, timeout_ms = wait })
            end
        end
        for _, job in pairs(jobs) do
            if selected[job.owner] and (job.write_issue or job.cancel_issue
                or (job.phase == "settled" and job.producer_reported == false)) then is_failed = true end
        end
        if not is_disposed then is_failed = dispose_shells(selected) or is_failed end
        if is_failed then fail("job_cleanup_failed") end
        return true
    end

    function service:close_owner(owner, cause)
        local agent = owner_agent(owner)
        local selected = { [owner] = true }
        for id, candidate in pairs(ctx.agent:tree(owner).agents) do
            if candidate.parent_session_id == owner or (agent.depth == 0 and candidate.root_session_id == owner) then selected[id] = true end
        end
        return close(selected, cause or "owner_disposed")
    end

    function service:close_tree(root, cause)
        local selected = {}
        for owner in pairs(ctx.agent:tree(root).agents) do selected[owner] = true end
        return close(selected, cause or "tree_drained")
    end

    function service:close_all(cause)
        is_closing = true
        local selected = {}
        for job in pairs(entries) do selected[job.owner] = true end
        for _, root in ipairs(ctx.agent:roots()) do
            for owner in pairs(ctx.agent:tree(root).agents) do selected[owner] = true end
        end
        return close(selected, cause or "application_closed")
    end

    ctx:effect(function()
        return ctx.agent:watch_inbox(function(owner, message)
            if not message.source then return end
            messages[owner] = (messages[owner] or 0) + 1
            signal(owner)
        end)
    end)
    ctx:provide("jobs", service)
end }
