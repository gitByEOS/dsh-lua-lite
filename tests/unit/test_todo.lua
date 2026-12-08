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

local function items(...)
    return Values.array({ ... })
end

local function agent_turn(id)
    return {
        session_id = id, root_session_id = id == "child" and "root" or id,
        turn_id = id .. "-turn", depth = id == "child" and 1 or 0, state = "running",
    }
end

local function assert_list(actual, expected)
    assert(type(actual) == "table", "当前清单不是表")
    assert(#actual == #expected, string.format("清单长度 %d 与 %d 不符", #actual, #expected))
    for index, item in ipairs(expected) do
        local got = actual[index]
        assert(type(got) == "table", "条目缺失")
        assert(got.content == item.content and got.status == item.status,
            string.format("第 %d 条应为 %s/%s", index, item.content, item.status))
        local fields = 0
        for key in pairs(got) do
            assert(key == "content" or key == "status", "多余字段 " .. tostring(key))
            fields = fields + 1
        end
        assert(fields == 2, "条目必须只有内容和状态")
    end
end

local function fixture(allow_parallel, seed)
    local agents = {
        root = { session_id = "root", root_session_id = "root", depth = 0 },
        child = { session_id = "child", root_session_id = "root", depth = 1, parent_session_id = "root" },
        other = { session_id = "other", root_session_id = "other", depth = 0 },
    }
    local state = { events = seed or host.array(), frames = 0 }
    local context = { session = {}, agent = {}, tools = {} }
    function context:provide(name, service) self[name] = service end
    function context.agent:require_agent(id)
        return agents[id] or error({ code = "agent_not_found" }, 0)
    end
    function context.session.event(turn, kind, fields)
        local stored = Values.copy(fields, 8)
        stored.kind, stored.session_id, stored.turn_id = kind, turn.session_id, turn.turn_id
        state.events[#state.events + 1] = stored
        return stored
    end
    function context.session.raw_events(session_id)
        local page = host.array()
        for _, event in ipairs(state.events) do
            if event.session_id == session_id then page[#page + 1] = event end
        end
        return page
    end
    function state:await(operation)
        if operation == "turn.frame" then self.frames = self.frames + 1; return end
        error("未处理宿主操作：" .. operation)
    end
    environment = state
    require("plugins.todo").setup(context, { allowParallelInProgress = allow_parallel })
    local definition
    function context.tools:register(_, descriptor, handler)
        definition, state.handler = descriptor, handler
    end
    require("plugins.tool_todo").setup(context)
    assert(definition.name == "todo_write" and definition.executor.kind == "lua", "未注册 todo_write")
    state.definition = definition
    return context.todo, state
end

local function open(allow_parallel, seed)
    local service, state = fixture(allow_parallel, seed)
    local function write(turn, todos)
        return state.handler(turn, { id = "call", name = "todo_write", arguments = { todos = todos } })
    end
    return service, state, write
end

local function writes_of(state, session_id)
    local count = 0
    for _, event in ipairs(state.events) do
        if event.session_id == session_id and event.kind == "todo/write" then count = count + 1 end
    end
    return count
end

local function test_ac_td_001()
    local service, state, write = open(false)
    local item_schema = state.definition.input_schema.properties.todos.items.properties
    assert(item_schema.id == nil and item_schema.priority == nil and item_schema.activeForm == nil, "工具声明了稳定身份")
    assert(item_schema.content ~= nil and item_schema.status ~= nil, "工具缺少内容或状态")
    local submitted = items(
        { content = "核对边界", status = "completed" },
        { content = "写功能清单", status = "in_progress" })
    write(agent_turn("root"), submitted)
    submitted[1].content, submitted[1].id = "篡改", "todo-1"
    submitted[2].status = "pending"
    assert_list(service:current("root"), {
        { content = "核对边界", status = "completed" },
        { content = "写功能清单", status = "in_progress" },
    })
    assert(state.events[1].kind == "todo/write" and state.frames == 1, "成功写入应留下整表事件")
    write(agent_turn("root"), items({ content = "只留新表", status = "pending" }))
    assert_list(service:current("root"), { { content = "只留新表", status = "pending" } })
    assert(writes_of(state, "root") == 2, "替换应再追加一条快照")
end

local function test_ac_td_002()
    local _, state, write = open(false)
    local receipt = write(agent_turn("root"), items(
        { content = "待做甲", status = "pending" },
        { content = "待做乙", status = "pending" },
        { content = "正在做", status = "in_progress" },
        { content = "做完甲", status = "completed" },
        { content = "做完乙", status = "completed" },
        { content = "做完丙", status = "completed" }))
    assert(receipt.state == "succeeded", "回执未成功")
    assert(receipt.value.pending == 2 and receipt.value.in_progress == 1 and receipt.value.completed == 3,
        "回执没有分别计数三种状态")
    assert(state.events[1].pending == nil and state.events[1].in_progress == nil and state.events[1].completed == nil,
        "计数不应写入事件")
end

local function test_ac_td_003()
    local service, state, write = open(false)
    local kept = items({ content = "已接受", status = "completed" })
    write(agent_turn("root"), kept)
    local invalid = {
        items({ content = "新条目", status = "pending" }, { content = "", status = "pending" }),
        items({ content = "新条目", status = "pending" }, { content = " \n\t", status = "completed" }),
        items({ content = "重复事项", status = "pending" }, { content = "重复事项", status = "completed" }),
        items({ content = "新条目", status = "pending", id = "row-1" }),
        items({ content = "新条目", status = "pending", priority = 1 }),
        items({ content = "新条目", status = "done" }),
        items({ content = "新条目", status = "IN_PROGRESS" }),
        items({ content = string.char(255), status = "pending" }),
    }
    for _, todos in ipairs(invalid) do
        expect_error("invalid_todo_arguments", function() write(agent_turn("root"), todos) end)
    end
    local arguments = { todos = items({ content = "新条目", status = "pending" }), extra = true }
    expect_error("invalid_todo_arguments", function()
        state.handler(agent_turn("root"), { id = "call", name = "todo_write", arguments = arguments })
    end)
    assert(writes_of(state, "root") == 1 and state.frames == 1, "拒绝的提交不能写事件")
    assert_list(service:current("root"), { { content = "已接受", status = "completed" } })
end

local function test_ac_td_004()
    local plugin = require("plugins.todo")
    local function reject(config)
        local provided = false
        local context = { provide = function() provided = true end }
        expect_error("invalid_todo_config", function() plugin.setup(context, config) end)
        assert(provided == false, "非法配置不应装上服务")
        local accepted, cause = plugin.validate(config)
        assert(accepted ~= true and type(cause) == "string" and cause ~= "", "非法配置应使加载失败")
    end
    reject(nil)
    for _, config in ipairs({
        {}, { allowParallelInProgress = "false" }, { allowParallelInProgress = "true" },
        { allowParallelInProgress = 0 }, { allowParallelInProgress = 1 },
    }) do reject(config) end
    for _, flag in ipairs({ true, false }) do
        local context = {}
        function context:provide(name, service) self[name] = service end
        plugin.setup(context, { allowParallelInProgress = flag })
        assert(type(context.todo.write) == "function", "显式布尔值应完成装配")
        assert(plugin.validate({ allowParallelInProgress = flag }) == true, "显式布尔值不应被拒绝")
    end
end

local function test_ac_td_005()
    local service, _, write = open(true)
    local receipt = write(agent_turn("root"), items(
        { content = "并行甲", status = "in_progress" },
        { content = "并行乙", status = "in_progress" },
        { content = "还没做", status = "pending" }))
    assert(receipt.state == "succeeded" and receipt.value.in_progress == 2, "并行提交应成功")
    assert_list(service:current("root"), {
        { content = "并行甲", status = "in_progress" },
        { content = "并行乙", status = "in_progress" },
        { content = "还没做", status = "pending" },
    })
end

local function test_ac_td_006()
    local service, state, write = open(false)
    write(agent_turn("root"), items({ content = "唯一进行", status = "in_progress" }))
    expect_error("invalid_todo_arguments", function()
        write(agent_turn("root"), items(
            { content = "进行甲", status = "in_progress" },
            { content = "进行乙", status = "in_progress" },
            { content = "顺便待做", status = "pending" }))
    end)
    assert(writes_of(state, "root") == 1 and state.frames == 1, "第二条进行中应拒绝整表且不写事件")
    assert_list(service:current("root"), { { content = "唯一进行", status = "in_progress" } })
end

local function test_ac_td_007()
    local service, state, write = open(false)
    write(agent_turn("root"), items({ content = "更早的计划", status = "pending" }))
    write(agent_turn("root"), items(
        { content = "最新甲", status = "completed" },
        { content = "最新乙", status = "pending" }))
    local shown = service:current("root")
    assert_list(shown, {
        { content = "最新甲", status = "completed" },
        { content = "最新乙", status = "pending" },
    })
    assert(#state.events == 2 and state.events[1].todos[1].content == "更早的计划", "更早事件应留在日志")
    assert_list(shown, state.events[2].todos)
    shown[1].content = "界面篡改"
    assert(service:current("root")[1].content == "最新甲", "界面读取不能改日志")
end

local function test_ac_td_008()
    local _, state, write = open(true)
    write(agent_turn("root"), items({ content = "关闭前旧表", status = "pending" }))
    write(agent_turn("root"), items(
        { content = "关闭前新表", status = "in_progress" },
        { content = "另一件并行", status = "in_progress" }))
    local closed = Values.copy(state.events, 16)
    local reopened, replayed = open(true, closed)
    assert(#replayed.events == #closed and replayed.frames == 0, "重新打开只回放日志，不新写事件")
    assert_list(reopened:current("root"), {
        { content = "关闭前新表", status = "in_progress" },
        { content = "另一件并行", status = "in_progress" },
    })
    for _, item in ipairs(reopened:current("root")) do
        assert(item.content ~= "关闭前旧表", "回放不应显示更早的快照")
    end
end

local function test_ac_td_009()
    local service, state, write = open(false)
    write(agent_turn("root"), items({ content = "父清单", status = "pending" }))
    write(agent_turn("child"), items({ content = "子清单", status = "in_progress" }))
    assert_list(service:current("root"), { { content = "父清单", status = "pending" } })
    assert_list(service:current("child"), { { content = "子清单", status = "in_progress" } })
    assert(state.events[1].session_id == "root" and state.events[2].session_id == "child", "事件应落在调用方会话")
    assert(writes_of(state, "root") == 1, "子会话写入不能覆盖父清单")
end

local function test_ac_td_010()
    local service, state, write = open(false)
    write(agent_turn("child"), items({ content = "子清单", status = "completed" }))
    write(agent_turn("root"), items({ content = "父清单", status = "pending" }))
    assert_list(service:current("child"), { { content = "子清单", status = "completed" } })
    assert_list(service:current("root"), { { content = "父清单", status = "pending" } })
    assert(writes_of(state, "child") == 1, "父会话写入不能覆盖子清单")
end

local function test_ac_td_011()
    local service, state = open(false)
    local todos = items({ content = "不该写入", status = "pending" })
    local function call(turn)
        state.handler(turn, { id = "call", name = "todo_write", arguments = { todos = todos } })
    end
    expect_error("todo_agent_required", function() call(agent_turn("ghost")) end)
    expect_error("todo_agent_required", function() call({ turn_id = "none", state = "running" }) end)
    expect_error("todo_agent_required", function() call({ session_id = "", state = "running" }) end)
    expect_error("todo_agent_required", function() call(nil) end)
    assert(#state.events == 0 and state.frames == 0, "没有 Agent 会话时不能写事件")
    assert_list(service:current("root"), {})
end

test_ac_td_001()
test_ac_td_002()
test_ac_td_003()
test_ac_td_004()
test_ac_td_005()
test_ac_td_006()
test_ac_td_007()
test_ac_td_008()
test_ac_td_009()
test_ac_td_010()
test_ac_td_011()
print("待办单测通过")
