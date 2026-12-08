local Values = require("cordis.values")
local dispatch
package.preload["bridge.host"] = function()
    return { null = Values.null, array = Values.array, await = function(operation, input)
        return dispatch(operation, input)
    end }
end
local Batch = require("plugins.tool_batch")

local function fixture(is_cancelled_after_receive)
    local running, pending, actions, entered = true, {}, {}, {}
    local descriptors = { before = {}, message = { is_concurrency_safe = false }, after = {},
        write = { is_concurrency_safe = true } }
    dispatch = function(operation, input)
        if operation == "turn.tool_start" then
            actions[#actions + 1] = "start:" .. input.name
            pending[#pending + 1] = input.id
            return true
        end
        assert(operation == "turn.tool_next")
        local id = table.remove(pending, 1)
        actions[#actions + 1] = "finish:" .. id
        if is_cancelled_after_receive then running = false end
        return { id = id, result = { state = "succeeded" } }
    end
    local options = {
        registry = { get = function(_, _, name) return descriptors[name] end }, context = {},
        access = function(name) return name == "write" and "write" or "compute" end,
        authorize = function(call) return call.id ~= "denied" end,
        on_call = function(call) entered[#entered + 1] = call.id end,
        bind_native = function() end, checkpoint = function() end,
        source_seq = function() return 1 end, timing = function() end,
        record = function() return { seq = 1 } end,
        max_parallel_tool_calls = 2, is_running = function() return running end,
    }
    for _, descriptor in pairs(descriptors) do descriptor.executor = { module = "tools.noop", export = "run" } end
    return options, actions, entered
end

local function call(name, id)
    return { name = name, id = id or name, arguments = {} }
end

local function exclusive_barrier()
    local options, actions = fixture()
    local results = Batch.run({ call("before"), call("message"), call("after") }, options)
    assert(table.concat(actions, ",") == "start:before,finish:before,start:message,finish:message,start:after,finish:after")
    assert(#results == 3 and results[3].state == "succeeded")
end

local function independent_calls_overlap()
    local options, actions = fixture()
    Batch.run({ call("before"), call("after") }, options)
    assert(table.concat(actions, ",") == "start:before,start:after,finish:before,finish:after")
end

local function declaration_does_not_expand_write()
    local options, actions = fixture()
    Batch.run({ call("before"), call("write"), call("after") }, options)
    assert(table.concat(actions, ",") == "start:before,finish:before,start:write,finish:write,start:after,finish:after")
end

local function rejected_calls_enter_before_checks()
    local options, actions, entered = fixture()
    local invalid = call("before", "invalid")
    invalid.arguments = "不是记录"
    local results = Batch.run({ call("unknown"), invalid, call("after", "denied") }, options)
    assert(table.concat(entered, ",") == "unknown,invalid,denied" and #actions == 0)
    assert(results[1].code == "unknown_tool" and results[2].code == "invalid_tool_arguments")
    assert(results[3].code == "permission_denied")
end

local function cancelled_queue_has_no_new_action()
    local options, actions, entered = fixture(true)
    local results = Batch.run({ call("before"), call("message"), call("after") }, options)
    assert(table.concat(entered, ",") == "before")
    assert(table.concat(actions, ",") == "start:before,finish:before")
    assert(results[2].state == "cancelled" and results[3].state == "cancelled")
end

for _, test in ipairs({ exclusive_barrier, independent_calls_overlap, declaration_does_not_expand_write,
    rejected_calls_enter_before_checks, cancelled_queue_has_no_new_action }) do test() end
print("工具批次单测通过：5")
