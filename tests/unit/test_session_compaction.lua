local Values = require("cordis.values")
local host = { null = Values.null, array = Values.array }
local clock = 0
function host.await(operation)
    if operation == "turn.clock" then clock = clock + 1000000; return { time = "现在", monotonic_ns = clock } end
    if operation == "turn.storage_frame" or operation == "turn.signal" then return true end
    if operation == "turn.wait" then return coroutine.yield("waiting") end
    error("未预期宿主操作：" .. operation)
end
package.preload["bridge.host"] = function() return host end
local Surface = require("plugins.session_surface")
local Recovery = require("plugins.session_recovery")

local function expect_error(code, callback)
    local is_success, issue = pcall(callback)
    assert(not is_success and type(issue) == "table" and issue.code == code,
        "错误码不符：" .. tostring(type(issue) == "table" and issue.code or issue))
end

local function store()
    local state = { headers = {}, events = {}, batches = {}, serial = 0 }
    function state:append_batch(events)
        if self.failure == "append" then error({ code = "storage_write_failed" }, 0) end
        local result = Values.copy(events, 64)
        for _, event in ipairs(result) do
            local log = self.events[event.session_id]
            assert(event.seq == #log + 1)
            self.serial = self.serial + 1
            event.event_id = self.serial
            log[#log + 1] = event
        end
        self.batches[#self.batches + 1] = result
        return Values.copy(result, 64)
    end
    function state:flush()
        if self.failure == "flush" then error({ code = "storage_result_unknown" }, 0) end
        return true
    end
    local function handle(self, header)
        return { header = header, append = function(_, events) return self:append_batch(events) end,
            flush = function() return self:flush() end,
            read = function() return { events = Values.copy(self.events[header.session_id], 64) } end }
    end
    function state:create(header)
        self.headers[#self.headers + 1], self.events[header.session_id] = header, {}
        return handle(self, header)
    end
    function state:open(session_id)
        for _, header in ipairs(self.headers) do if header.session_id == session_id then return handle(self, header) end end
        error("会话不存在")
    end
    function state:load_tree() return { headers = Values.copy(self.headers, 32) } end
    return state
end

local function fixture(storage)
    storage = storage or store()
    local context = { session_persistence = storage }
    function context:provide(_, service) self.session = service end
    require("plugins.session").setup(context)
    return context.session, storage
end

local function begin(session, turn_id, text, is_continuation)
    local turn = session.admit({ session_id = "root" }, { session_id = "root", root_session_id = "root",
        turn_id = turn_id, depth = 0 })
    session.begin(turn, { prompt = text }, "project", is_continuation)
    turn.step = 1
    return turn
end

local function prepared(images)
    local session, storage = fixture()
    session.register({ session_id = "root", root_session_id = "root", depth = 0 })
    local old = begin(session, "old", string.rep("旧输入", 100))
    session.tool_exchange(old, "读取历史", { { id = "old-call", name = "read_file", raw = '{"path":"old"}' } },
        { { state = "succeeded", value = string.rep("旧结果", 100) } }, { { encrypted_content = "秘密" } }, {})
    session.finish(old, "succeeded", nil, string.rep("旧答案", 100))
    local turn = begin(session, "current", "当前用户意图")
    session.tool_exchange(turn, "最新工具", { { id = "latest", name = "read_file", raw = '{"path":"new"}' } },
        { { state = "succeeded", value = "新结果" } }, nil, { images })
    local input = session.model_input(turn)
    input.max_context = 4096
    local event = session.event(turn, "model_input", { purpose = "conversation", messages = Surface.public_messages(input.messages),
        _private = { request = input, options = {} } })
    return session, storage, turn, event
end

local function draft_for(session, turn, event, name)
    local draft = assert(session.compaction_snapshot(turn, event.seq))
    draft.compaction_id, draft.model_input_seq = name or "compact", event.seq
    draft.text = Surface.checkpoint("历史任务和读取结果已汇总").text
    return draft
end

local function start(session, turn, draft)
    local fields = Values.copy(draft, 64)
    fields.nodes, fields.text = nil, nil
    return session.event(turn, "compaction/start", fields)
end

local function deterministic_surface()
    assert(Surface.encode({ z = 1, a = Values.array(), n = Values.null, q = '中\n"\\\0' })
        == '{"a":[],"n":null,"q":"中\\n\\"\\\\\\u0000","z":1}')
    assert(not pcall(Surface.encode, { bad = "\255" }))
    assert(not pcall(Surface.encode, { bad = 0 / 0 }))
    assert(not pcall(Surface.encode, { [1] = "缺口", [3] = "坏" }))
    local cyclic = {}; cyclic.self = cyclic
    assert(not pcall(Surface.encode, cyclic))
    local messages = { { role = "user", text = "正文", _source_seq = 3, _message_index = 1,
        provider_items = { { encrypted_content = "秘密" } }, images = { { media_type = "image/png",
            size_bytes = 4, sha256 = "digest", data = "base64" } } } }
    for _, text in ipairs({ "", " \n\t", "　", "   ", utf8.char(133, 5760, 8232, 8233, 8287) }) do
        assert(not Surface.has_text(text))
        assert(not pcall(Surface.checkpoint, text))
    end
    assert(Surface.has_text("　有效摘要 "))
    local encoded = Surface.encode(Surface.public_messages(messages))
    assert(not encoded:find("_source") and not encoded:find("base64") and not encoded:find("秘密"))
    local material = Surface.material({ { seq = 3, messages = messages } })
    assert(#material == 2 and material[1].images == nil and material[1].text:find('"source_seq":3'))
    assert(#material[2].images == 1 and material[2].images[1].data == "base64")
    messages[1].images[2] = Values.copy(messages[1].images[1], 32)
    material = Surface.material({ { seq = 3, messages = messages } })
    assert(#material == 3 and #material[2].images == 1 and #material[3].images == 1)
    assert(material[2].images[1].data == material[3].images[1].data)
end

local function replacement_and_restore()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    assert(#draft.nodes == 5 and #draft.shadowed_seqs == 3 and #draft.retained_seqs == 2)
    assert(#draft.nodes[2].messages == 2 and draft.nodes[2].messages[1]._message_index == 1)
    assert(session.model_input(turn).messages[1]._source_seq == nil)
    start(session, turn, draft)
    expect_error("compaction_busy", function() session.inbox(turn, { text = "通知", source = { run_id = "pending" } }) end)
    local events = assert(session.commit_compaction(turn, draft))
    assert(#events == 3 and #storage.batches[#storage.batches] == 3)
    assert(events[2].summary_seq == events[1].seq and events[3].state == "succeeded")
    local messages = session.model_input(turn).messages
    assert(#messages == 4 and messages[1].text == draft.text and messages[2].text == "当前用户意图")
    assert(messages[3].tool_calls[1].id == "latest" and messages[4].tool_call_id == "latest")
    assert(Surface.encode(session.history("root").messages):find("_source_seq") == nil)
    session.finish(turn, "succeeded", nil, "完成")
    local restored = fixture(storage)
    restored.restore("root")
    assert(Surface.encode(restored.model_input(turn).messages) == Surface.encode(session.model_input(turn).messages))
    local count = #storage.events.root
    restored.restore("root")
    assert(#storage.events.root == count)
end

local function failure_and_lock()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    local before = Surface.encode(session.model_input(turn).messages)
    start(session, turn, draft)
    expect_error("compaction_busy", function() start(session, turn, draft) end)
    draft.text = Surface.checkpoint(string.rep("过长", 1300)).text
    assert(session.commit_compaction(turn, draft) == nil)
    session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "failed", code = "not_shorter" })
    assert(before == Surface.encode(session.model_input(turn).messages))
    draft = draft_for(session, turn, event, "retry")
    start(session, turn, draft)
    storage.failure = "flush"
    expect_error("storage_result_unknown", function() session.commit_compaction(turn, draft) end)
    assert(event._private == nil)
    assert(Surface.encode(session.history("root").messages) == Surface.encode(event.messages))
    expect_error("storage_result_unknown", function() session.model_input(turn) end)
    expect_error("storage_result_unknown", function()
        session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "failed", code = "late" })
    end)
    storage.failure = nil
    local restored = fixture(storage)
    restored.restore("root")
    assert(restored.model_input(turn).messages[1].text == draft.text)
end

local function orphan_and_auxiliary_tools()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    session.event(turn, "model_output", { purpose = "compaction", _private = { response = { text = "拒绝工具",
        calls = host.array({ { id = "never-run", name = "write", raw = "{}" } }) } } })
    local restored = fixture(storage)
    restored.restore("root")
    local is_closed, terminal = false, nil
    for _, fact in ipairs(storage.events.root) do
        assert(fact.call_id ~= "never-run")
        if fact.kind == "compaction/end" then is_closed = fact.state == "interrupted" end
        if fact.kind == "terminal" then terminal = fact end
    end
    assert(is_closed and terminal.state == "cancelled")
    local count = #storage.events.root
    fixture(storage).restore("root")
    assert(#storage.events.root == count)
end

local function corrupted_log()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    session.commit_compaction(turn, draft)
    table.remove(storage.events.root)
    expect_error("compaction_log_inconsistent", function() fixture(storage).restore("root") end)
    local session2, storage2, turn2 = prepared()
    session2.event(turn2, "model_output", { state = "failed" })
    local log = storage2.events.root
    log[#log].kind, log[#log].compaction_id = "compaction/replace", "orphan"
    expect_error("compaction_log_inconsistent", function() fixture(storage2).restore("root") end)
end

local function notification_turn_and_system()
    local session, _, turn, event = prepared()
    session.finish(turn, "succeeded", nil, "结束")
    turn = begin(session, "notification", nil, true)
    session.inbox(turn, { text = "当前通知", source = { run_id = "child" } })
    session.event(turn, "message_batch", { _private = { messages = host.array({ { role = "system", text = "固定系统指令" } }) } })
    local input = session.model_input(turn); input.max_context = 4096
    event = session.event(turn, "model_input", { _private = { request = input, options = {} } })
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    session.commit_compaction(turn, draft)
    local messages = session.model_input(turn).messages
    assert(messages[1].text == draft.text and messages[#messages].role == "system")
    assert(messages[#messages - 1].text == "当前通知")
    local found_input, found_inbox = false, false
    for _, message in ipairs(messages) do
        if message.text == "当前用户意图" then found_input = true end
        if message.text == "当前通知" then found_inbox = true end
    end
    assert(found_input and found_inbox)
end

local function concurrent_pending_and_commit()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    local append = storage.append_batch
    storage.append_batch = function(self, events)
        local result = append(self, events)
        if self.is_pausing and coroutine.isyieldable() then coroutine.yield("stored") end
        return result
    end
    storage.is_pausing = true
    local pending = coroutine.create(function()
        return session.event({ session_id = "root", root_session_id = "root", turn_id = host.null },
            "inbox_pending", { text = "子已结束", source = { run_id = "background" } })
    end)
    local is_pending, state = coroutine.resume(pending)
    assert(is_pending and state == "stored")
    local commit = coroutine.create(function() return session.commit_compaction(turn, draft) end)
    local is_committing, commit_state = coroutine.resume(commit)
    assert(is_committing and commit_state == "stored")
    local is_waiting, waiting = coroutine.resume(commit)
    assert(is_waiting and waiting == "waiting" and coroutine.status(commit) == "suspended")
    assert(session.model_input(turn).messages[1].text ~= draft.text)
    assert(coroutine.resume(pending))
    assert(coroutine.resume(commit) and coroutine.status(commit) == "dead")
    local messages = session.model_input(turn).messages
    assert(messages[1].text == draft.text and #session.pending("root") == 1)
    local log = storage.events.root
    assert(log[#log - 1].summary_seq == log[#log - 2].seq)
end

local function partition_and_image_identity()
    local images = host.array({ { media_type = "image/png", size_bytes = 4, sha256 = "repeat", data = "AAAA" },
        { media_type = "image/png", size_bytes = 4, sha256 = "repeat", data = "AAAA" } })
    local session, storage, turn, event = prepared(images)
    local draft = draft_for(session, turn, event)
    local invalid = Values.copy(draft, 64)
    invalid.shadowed_seqs[1] = invalid.retained_seqs[1]
    expect_error("compaction_snapshot_changed", function() start(session, turn, invalid) end)
    assert(session.compaction_snapshot(turn, event.seq))
    start(session, turn, draft)
    invalid = Values.copy(draft, 64); invalid.retained_seqs = host.array({})
    expect_error("compaction_snapshot_changed", function() session.commit_compaction(turn, invalid) end)
    invalid = Values.copy(draft, 64); invalid.text = "未包装摘要"
    expect_error("compaction_invalid_draft", function() session.commit_compaction(turn, invalid) end)
    session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "cancelled", code = "turn_cancelled" })
    session.finish(turn, "succeeded", nil, "结束")
    local restored = fixture(storage)
    restored.restore("root")
    local next_turn = begin(restored, "images", "保留原图")
    local input = restored.model_input(next_turn); input.max_context = 4096
    event = restored.event(next_turn, "model_input", { _private = { request = input, options = {} } })
    draft = draft_for(restored, next_turn, event, "images")
    start(restored, next_turn, draft)
    restored.commit_compaction(next_turn, draft)
    local messages = restored.model_input(next_turn).messages
    local is_found = false
    for _, message in ipairs(messages) do
        if message.images then
            is_found = true
            assert(#message.images == 2 and message.images[1].data == message.images[2].data)
        end
    end
    assert(is_found)
end

local function cancellation_before_append()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    local count, await = #storage.events.root, host.await
    local is_interrupted = false
    host.await = function(operation, input)
        if operation == "turn.clock" and not is_interrupted then
            turn.state, is_interrupted = "cancelling", true
        end
        return await(operation, input)
    end
    local is_success, issue = pcall(session.commit_compaction, turn, draft)
    host.await = await
    assert(not is_success and issue.code == "turn_cancelled")
    assert(#storage.events.root == count)
    session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "cancelled", code = "turn_cancelled" })
end

local function invalid_end_never_persists()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    local count = #storage.events.root
    expect_error("compaction_invalid_draft", function()
        session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "invalid", code = "invalid" })
    end)
    assert(#storage.events.root == count)
    session.event(turn, "compaction/end", { compaction_id = draft.compaction_id, state = "failed", code = "safe" })
end

local function original_system_header()
    local session = fixture()
    session.register({ session_id = "root", root_session_id = "root", depth = 0 })
    session.event({ session_id = "root", root_session_id = "root", turn_id = host.null }, "message_batch", {
        _private = { messages = host.array({ { role = "system", text = "固定系统指令" },
            { role = "developer", text = "固定开发约束" } }) } })
    local old = begin(session, "header-old", string.rep("旧历史", 100))
    session.finish(old, "succeeded", nil, string.rep("旧答案", 100))
    local turn = begin(session, "header-current", "当前意图")
    local input = session.model_input(turn); input.max_context = 4096
    local event = session.event(turn, "model_input", { purpose = "conversation", _private = { request = input } })
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    session.commit_compaction(turn, draft)
    local messages = session.model_input(turn).messages
    assert(messages[1].role == "system" and messages[2].role == "developer")
    assert(messages[3].text == draft.text and messages[4].text == "当前意图")
end

local function cancellation_after_append()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    local append = storage.append_batch
    storage.append_batch = function(self, events)
        local stored = append(self, events)
        if events[1].kind == "compaction/summary" then turn.state = "cancelling" end
        return stored
    end
    local events = session.commit_compaction(turn, draft)
    assert(events[3].state == "succeeded" and turn.state == "cancelling")
    assert(session.model_input(turn).messages[1].text == draft.text)
end

local function source_watermark()
    local session, storage, turn, event = prepared()
    local draft = draft_for(session, turn, event)
    start(session, turn, draft)
    session.commit_compaction(turn, draft)
    local input = session.model_input(turn); input.max_context = 4096
    local stale = session.event(turn, "model_input", { purpose = "conversation", _private = { request = input } })
    local repeated = draft_for(session, turn, stale, "shorter")
    repeated.text = Surface.checkpoint("短摘要").text
    start(session, turn, repeated)
    assert(session.commit_compaction(turn, repeated))
    local watermark = session.raw_events("root")[stale.seq]
    watermark._private.request.messages = session.model_input(turn).messages
    assert(session.compaction_snapshot(turn, stale.seq) == nil)
end

local function nested_open_tag_is_rejected()
    local session, _, turn, event = prepared()
    turn.max_context = 4096
    local context = { session = session }
    function context:provide(_, service) self.compaction = service end
    require("plugins.compaction").setup(context)
    local recorded = {}
    local status = context.compaction:recover(turn, {
        code = "context_window_exceeded", model_input_seq = event.seq,
    }, {
        invoke = function() return "<summary>\n外层<summary>内层\n</summary>" end,
        record = function(kind, fields) recorded[#recorded + 1] = { kind = kind, fields = fields } end,
        publish = function() end,
        check_running = function() end,
    })
    assert(status == "unchanged")
    assert(recorded[1].kind == "compaction/start")
    assert(recorded[2].kind == "compaction/end" and recorded[2].fields.state == "failed"
        and recorded[2].fields.code == "invalid_compaction_summary")
end

local tests = { deterministic_surface, replacement_and_restore, failure_and_lock, orphan_and_auxiliary_tools,
    corrupted_log, notification_turn_and_system, concurrent_pending_and_commit, partition_and_image_identity,
    cancellation_before_append, invalid_end_never_persists, original_system_header, cancellation_after_append,
    source_watermark, nested_open_tag_is_rejected }
for _, test in ipairs(tests) do test() end
print("会话压缩Lua单测通过：" .. #tests)
