local Values = require("cordis.values")
local host = { null = Values.null, array = Values.array }
local clock = 0
function host.await(operation)
    if operation == "turn.clock" then clock = clock + 1000000; return { time = "现在", monotonic_ns = clock } end
    if operation == "turn.storage_frame" then return true end
    error("恢复不得发起模型或工具：" .. operation)
end
package.preload["bridge.host"] = function() return host end

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "错误码不符：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function storage_fixture()
    local storage = { headers = {}, events = {}, batches = {}, serial = 0 }
    function storage:append_batch(events)
        if self.failure then error({ code = self.failure }, 0) end
        local stored = Values.copy(events, 64)
        for _, event in ipairs(stored) do
            local log = self.events[event.session_id]
            assert(event.seq == #log + 1)
            for _, previous in ipairs(log) do assert(not event.event_key or event.event_key ~= previous.event_key) end
            self.serial = self.serial + 1
            event.event_id, log[#log + 1] = self.serial, event
        end
        self.batches[#self.batches + 1] = stored
        return Values.copy(stored, 64)
    end
    function storage:flush() return true end
    local function handle(header)
        return { header = Values.copy(header, 32), append = function(_, events) return storage:append_batch(events) end,
            flush = function() return storage:flush() end,
            read = function() return { events = Values.copy(storage.events[header.session_id], 64) } end }
    end
    function storage:create(header)
        assert(not self.events[header.session_id])
        self.headers[#self.headers + 1], self.events[header.session_id] = Values.copy(header, 32), {}
        return handle(header)
    end
    function storage:open(session_id)
        for _, header in ipairs(self.headers) do if header.session_id == session_id then return handle(header) end end
        error("会话不存在")
    end
    function storage:load_tree() return { headers = Values.copy(self.headers, 32) } end
    return storage
end

local function fixture(storage)
    storage = storage or storage_fixture()
    local context = { session_persistence = storage }
    function context:provide(_, service) self.session = service end
    require("plugins.session").setup(context)
    return context.session, storage
end

local function identity(run_id, turn_id)
    return { session_id = "child", root_session_id = "root", parent_session_id = "root",
        parent_turn_id = "parent-" .. run_id, parent_call_id = "call-" .. run_id,
        turn_id = turn_id or "turn-" .. run_id, run_id = run_id, depth = 1 }
end

local details = { mode = "continuable", provider = "spawn", name = "worker", permission_mode = "read-only",
    prompt = "初始任务", description = "核验" }
local sender = { session_id = "root", name = "lead", root_session_id = "root" }

local function prepared(mode)
    local session, storage = fixture()
    session.register({ session_id = "root", root_session_id = "root", depth = 0 })
    local descriptor = Values.copy(details, 32)
    descriptor.mode = mode or descriptor.mode
    session.register_child(identity("initial"), descriptor)
    return session, storage
end

local function begin(session, current, is_continuation)
    local turn = session.admit({ session_id = current.session_id }, current)
    session.begin(turn, { prompt = "初始任务" }, "project", is_continuation)
    return turn
end

local function count(events, kind, run_id)
    local result = 0
    for _, event in ipairs(events) do
        if event.kind == kind and (not run_id or event.run_id == run_id or (event.source or {}).run_id == run_id) then
            result = result + 1
        end
    end
    return result
end

local function descriptor_and_catalog()
    local session, storage = prepared()
    local descriptor, catalog = session.descriptor("child"), session.catalog("root")
    assert(descriptor.mode == "continuable" and descriptor.provider == "spawn")
    assert(descriptor.name == "worker" and descriptor.permission_mode == "read-only")
    assert(#catalog == 1 and catalog[1].child_session_id == "child" and catalog[1].mode == descriptor.mode)
    assert(#storage.batches[1] == 3, "目录、描述和首次运行必须同批提交")
    descriptor.mode, catalog[1].name = "one-shot", "篡改"
    assert(session.descriptor("child").mode == "continuable" and session.catalog("root")[1].name == "worker")
    assert(session.descriptor("root") == nil and session.descriptor("missing") == nil)
    assert(#session.catalog("child") == 0)
end

local function initial_message_and_order()
    local session = prepared()
    local first = session.queue_message(sender, "child", "初始任务", "z-first")
    session.queue_message(sender, "child", "追加任务", "a-second")
    local turn = begin(session, identity("initial"))
    assert(#session.model_input(turn).messages == 0, "可继续子不能重复写普通输入")
    local pending = session.pending("child")
    assert(#pending == 2 and pending[1].source.message_id == "z-first")
    assert(pending[2].source.message_id == "a-second" and first.source.kind == "agent-message")
    assert(first.source.sender_session_id == "root" and first.source.sender_name == "lead")
    assert(first.source.target_session_id == "child")
    assert(first.text:find("初始任务", 1, true))
    local event, accepted = session.inbox(turn, pending[1])
    assert(event.kind == "inbox" and accepted == nil)
    assert(#session.pending("child") == 1 and session.pending("child")[1].text:find("追加任务", 1, true))
    session.inbox(turn, pending[2])
    local messages = session.model_input(turn).messages
    assert(#session.pending("child") == 0 and #messages == 2)
    assert(messages[1].text:find("初始任务", 1, true) and messages[2].text:find("追加任务", 1, true))
    assert(messages[1].source.message_id == "z-first" and messages[2].source.message_id == "a-second")
    assert(count(session.raw_events("child"), "input") == 0)
    assert(count(session.raw_events("child"), "subagent_completed") == 0)
    for _, fact in ipairs(session.raw_events("child")) do
        if fact.kind == "inbox_claimed" then
            assert(fact.source.kind == "agent-message" and fact.source.message_id == fact.message_ids[1])
        end
    end
    local legacy = prepared("one-shot")
    local legacy_turn = begin(legacy, identity("initial"))
    assert(legacy.model_input(legacy_turn).messages[1].text == "初始任务")
end

local function current_activation_and_legacy_completion()
    local session, storage = prepared()
    session.complete_activation(session.header("child"), { state = "succeeded", text = "初次答案" })
    local original = Values.copy(session.header("child"), 32)
    local current = identity("next")
    local created = session.begin_activation(current, details)
    assert(created.kind == "activation_created" and created.run_id == "next")
    assert(created.source.parent_turn_id == current.parent_turn_id and created.permission_mode == "read-only")
    assert(session.header("child").run_id == original.run_id)
    current.name, current.omit_closing_text = "worker", true
    local notification = session.complete_activation(current, { state = "succeeded", text = "已单独回报" })
    assert(notification.source.run_id == "next" and notification.source.parent_turn_id == current.parent_turn_id)
    assert(notification.source.parent_session_id == "root" and not notification.text:find("已单独回报"))
    assert(count(storage.events.child, "activation_finished", "initial") == 1)
    assert(count(storage.events.child, "activation_finished", "next") == 1)
    assert(#storage.batches[#storage.batches] == 2)
    assert(#session.pending("root") == 2)
end

local function message_claim_and_legacy_notification()
    local session = prepared()
    session.complete_activation(session.header("child"), { state = "succeeded", text = "初次答案" })
    session.queue_message({ session_id = "child", name = "worker", root_session_id = "root" }, "root", "正文", "message")
    local turn = session.admit({ session_id = "root" }, { session_id = "root", turn_id = "parent", depth = 0 })
    session.begin(turn, {}, "project", true)
    local pending = session.pending("root")
    local completed, inbox = session.inbox(turn, pending[1])
    assert(completed.kind == "subagent_completed" and inbox.kind == "inbox")
    assert(#session.pending("root") == 1 and session.pending("root")[1].source.message_id == "message")
    session.inbox(turn, pending[2])
    assert(#session.pending("root") == 0)
end

local function repair_new_run_and_pending()
    local session, storage = prepared()
    local first = begin(session, identity("initial"))
    session.finish(first, "succeeded", nil, "初次已完成")
    session.complete_activation(session.header("child"), { state = "succeeded", text = "初次已完成" })
    session.begin_activation(identity("next"), details)
    session.queue_message(sender, "child", "已认领", "claimed")
    session.queue_message(sender, "child", "未认领", "pending")
    local turn = begin(session, identity("next"), true)
    session.inbox(turn, session.pending("child")[1])
    session.event(turn, "model_output", { _private = { response = { text = "写入", calls = {
        { id = "write", name = "create_file", raw = "{}" }, { id = "unknown", name = "edit_file", raw = "{}" } } } } })
    session.event(turn, "tool_started", { call_id = "write" })
    session.event(turn, "tool_result", { call_id = "write", result = { state = "succeeded", value = "已落盘" } })
    session.event(turn, "tool_started", { call_id = "unknown" })
    local restored = fixture(storage)
    restored.restore("root")
    assert(count(storage.events.child, "activation_finished", "initial") == 1)
    assert(count(storage.events.child, "activation_finished", "next") == 1)
    assert(#restored.pending("child") == 1 and restored.pending("child")[1].source.message_id == "pending")
    local messages = restored.model_input(turn).messages
    assert(messages[#messages - 1].result.value == "已落盘")
    assert(messages[#messages].result.code == "tool_outcome_unknown")
    assert(restored.pending("root")[2].source.run_id == "next")
    assert(restored.pending("root")[2].source.code == "turn_interrupted")
    local child_count, parent_count = #storage.events.child, #storage.events.root
    fixture(storage).restore("root")
    assert(#storage.events.child == child_count and #storage.events.root == parent_count)
end

local function repair_success_and_unstarted_run()
    local session, storage = prepared()
    local first = begin(session, identity("initial"))
    session.finish(first, "succeeded", nil, "原答案")
    session.complete_activation(session.header("child"), { state = "succeeded", text = "原答案" })
    session.begin_activation(identity("success"), details)
    local turn = begin(session, identity("success"), true)
    session.finish(turn, "succeeded", nil, "新答案")
    fixture(storage).restore("root")
    local restored = fixture(storage)
    restored.restore("root")
    assert(restored.pending("root")[2].source.state == "succeeded")
    assert(restored.pending("root")[2].text:find("新答案"))
    restored.begin_activation(identity("unstarted"), details)
    local last = fixture(storage)
    last.restore("root")
    assert(last.pending("root")[3].source.code == "turn_interrupted")
    assert(not last.pending("root")[3].text:find("新答案"), "未开跑不能借用旧答案")
end

local function invalid_descriptor_and_ownership()
    local session, storage = prepared()
    local descriptor
    for _, event in ipairs(storage.events.child) do if event.kind == "subagent/descriptor" then descriptor = event end end
    descriptor.child_session_id = "another"
    local restored = fixture(storage)
    restored.restore("root")
    expect_error("subagent_descriptor_invalid", function() restored.descriptor("child") end)
    local valid, valid_storage = prepared()
    local catalog
    for _, event in ipairs(valid_storage.events.root) do if event.kind == "subagent/catalog" then catalog = event end end
    catalog.provider = "another"
    local invalid = fixture(valid_storage)
    invalid.restore("root")
    expect_error("subagent_descriptor_invalid", function() invalid.descriptor("child") end)
    local legacy = fixture()
    legacy.register({ session_id = "root", root_session_id = "root", depth = 0 })
    legacy.register(identity("legacy"))
    assert(legacy.descriptor("child") == nil)
    expect_error("subagent_not_resumable", function() legacy.begin_activation(identity("new"), details) end)
end

local function catalog_cannot_borrow_another_parent()
    local session, storage = prepared()
    session.register({ session_id = "another-root", root_session_id = "another-root", depth = 0 })
    local entry = Values.copy(storage.events.root[1], 32)
    entry.session_id, entry.root_session_id, entry.seq = "another-root", "another-root", 1
    storage.serial = storage.serial + 1
    entry.event_id = storage.serial
    storage.events["another-root"][1] = entry
    local restored = fixture(storage)
    restored.restore("root")
    expect_error("subagent_descriptor_invalid", function() restored.catalog("another-root") end)
end

local function permission_and_identity_ceiling()
    local session, storage = prepared()
    local before = #storage.events.child
    local raised = Values.copy(details, 32)
    raised.permission_mode = "workspace-write"
    expect_error("subagent_descriptor_invalid", function() session.begin_activation(identity("raised"), raised) end)
    local other_parent = identity("foreign")
    other_parent.parent_session_id = "another"
    expect_error("subagent_descriptor_invalid", function() session.begin_activation(other_parent, details) end)
    assert(#storage.events.child == before)
    session.register({ session_id = "another-root", root_session_id = "another-root", depth = 0 })
    expect_error("subagent_message_invalid", function()
        session.queue_message(sender, "another-root", "越树", "foreign")
    end)
    assert(#session.pending("another-root") == 0)
end

local function repair_all_runs_and_last_turn_result()
    local session, storage = prepared()
    local first = begin(session, identity("initial"))
    session.finish(first, "succeeded", nil, "上轮正文")
    local second = identity("initial", "second-turn")
    begin(session, second, true)
    session.begin_activation(identity("another-open"), details)
    local restored = fixture(storage)
    restored.restore("root")
    assert(count(storage.events.child, "activation_finished", "initial") == 1)
    assert(count(storage.events.child, "activation_finished", "another-open") == 1)
    assert(restored.pending("root")[1].source.code == "turn_interrupted")
    assert(not restored.pending("root")[1].text:find("上轮正文"), "中断轮不能借前轮成功正文")
    local total = #storage.events.child
    fixture(storage).restore("root")
    assert(#storage.events.child == total)
end

local function rejected_activation_is_not_completed()
    local session, storage = prepared()
    session.reject_activation(identity("initial"))
    fixture(storage).restore("root")
    assert(count(storage.events.child, "activation_finished") == 0)
    assert(count(storage.events.root, "inbox_pending") == 0)
end

local function pending_failure_is_not_admission()
    local session, storage = prepared()
    storage.failure = "storage_write_failed"
    expect_error("storage_write_failed", function() session.queue_message(sender, "child", "不能接纳", "failed") end)
    assert(#session.pending("child") == 0)
    assert(count(storage.events.child, "inbox_pending") == 0)
end

local tests = { descriptor_and_catalog, initial_message_and_order, current_activation_and_legacy_completion,
    message_claim_and_legacy_notification, repair_new_run_and_pending, repair_success_and_unstarted_run,
    invalid_descriptor_and_ownership, catalog_cannot_borrow_another_parent, permission_and_identity_ceiling,
    repair_all_runs_and_last_turn_result, rejected_activation_is_not_completed, pending_failure_is_not_admission }
for _, test in ipairs(tests) do test() end
print("可继续会话Lua单测通过：" .. #tests)
