local host = require("bridge.host")

local function render_prompt(goal, round)
    return "<goal_round>\n目标：" .. goal.objective .. "\n轮次：" .. round .. "/" .. goal.max_goal_rounds
        .. "\n在同一会话继续完成该目标。完成前核对证据，再用 complete 标记；不要派生子代理。\n</goal_round>"
end

return { inject = { goal = true, agent = true, session = true, subagent = false }, setup = function(ctx)
    local attempts, installed = {}, true
    local driver = {}

    local function each_session(callback)
        if ctx.agent.roots == nil or ctx.agent.list == nil then return end
        local seen = {}
        for _, root_id in ipairs(ctx.agent:roots()) do
            local listed = ctx.agent:list(root_id)
            for _, agent in ipairs(listed and listed.agents or {}) do
                if not seen[agent.session_id] then
                    seen[agent.session_id] = true
                    callback(agent.session_id)
                end
            end
        end
    end

    local function turn_of(session_id)
        local agent = ctx.agent:get(session_id)
        return {
            session_id = session_id, root_session_id = agent.root_session_id or session_id,
            turn_id = agent.turn_id or ("goal-driver:" .. session_id), depth = agent.depth or 0, state = "idle",
        }
    end

    local function descendants_settled(session_id)
        if ctx.subagent == nil then return true end
        return ctx.subagent:is_settled(session_id) == true
    end

    local function pause_cancelled(session_id, attempt)
        local goal = ctx.goal:get(session_id)
        if not goal or goal.phase ~= "active" or goal.activation ~= "armed" then return false end
        if goal.id ~= attempt.id or goal.revision ~= attempt.revision then return false end
        ctx.goal:pause(turn_of(session_id), { id = goal.id, revision = goal.revision })
        return true
    end

    -- 只向原会话排队。不调用 admit，也不调用子代理 start。
    local function queue_round(session_id, goal)
        local round = goal.rounds_started + 1
        local message_id = "goal-msg-" .. host.await("turn.resource_id")
        local message = {
            text = render_prompt(goal, round),
            source = {
                kind = "goal", goal_id = goal.id, revision = goal.revision, round = round, message_id = message_id,
            },
        }
        ctx.agent:enqueue(session_id, message)
        attempts[session_id] = {
            id = goal.id, revision = goal.revision, round = round, message_id = message_id,
            phase = "queued", cancelled = false,
        }
    end

    function driver:on_idle(session_id)
        if not installed then return end
        local attempt = attempts[session_id]
        if attempt and attempt.cancelled then
            attempts[session_id] = nil
            if pause_cancelled(session_id, attempt) then return end
        end
        if attempts[session_id] and attempts[session_id].phase == "queued" then return end
        if attempts[session_id] and attempts[session_id].phase == "entered" then attempts[session_id] = nil end
        local goal = ctx.goal:get(session_id)
        if not goal or goal.phase ~= "active" or goal.activation ~= "armed" then return end
        local agent = ctx.agent:get(session_id)
        if not agent or agent.state ~= "idle" then return end
        if not descendants_settled(session_id) then return end
        if goal.rounds_started >= goal.max_goal_rounds then
            ctx.goal:block(turn_of(session_id), { id = goal.id, revision = goal.revision }, {
                code = "round-limit", message = "已达到轮次上限 " .. goal.max_goal_rounds .. "，停止自动续跑",
            })
            return
        end
        queue_round(session_id, goal)
    end

    function driver:on_enter_step(session_id, message)
        if not installed then return false end
        local source = type(message) == "table" and message.source or nil
        local attempt = attempts[session_id]
        if type(source) ~= "table" or source.kind ~= "goal" or not attempt or attempt.cancelled
            or attempt.phase ~= "queued" then return false end
        if source.goal_id ~= attempt.id or source.revision ~= attempt.revision
            or source.round ~= attempt.round or source.message_id ~= attempt.message_id then
            return false
        end
        ctx.goal:admit_round(turn_of(session_id), {
            goal_id = source.goal_id, revision = source.revision, round = source.round,
        })
        attempt.phase = "entered"
        return true
    end

    function driver:reject_reservation(session_id)
        local attempt = attempts[session_id]
        if attempt and attempt.phase == "queued" then attempts[session_id] = nil end
    end

    function driver:on_cancel(session_id, cause)
        if not installed then return end
        local attempt = attempts[session_id]
        local message_id = type(cause) == "table" and cause.message_id or nil
        if attempt and message_id == attempt.message_id
            and (attempt.phase == "queued" or attempt.phase == "entered") then
            attempt.cancelled = true
            return
        end
        if attempt and attempt.phase == "queued" then attempts[session_id] = nil end
        ctx.goal:disarm(session_id)
    end

    function driver:unload()
        installed = false
        attempts = {}
        each_session(function(session_id) ctx.goal:disarm(session_id) end)
    end

    function driver:on_process_close()
        self:unload()
    end

    -- 后挂不改本进程激活：已 armed 保持 armed，已 disarmed 保持 disarmed。
    ctx:provide("goal_round_driver", driver)
    return function() driver:unload() end
end }
