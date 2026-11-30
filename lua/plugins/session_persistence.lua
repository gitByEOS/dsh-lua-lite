local host = require("bridge.host")

local function fail(code) error({ code = code }, 0) end

return { setup = function(ctx)
    local service, handles = {}, {}
    ctx:effect(function()
        return function()
            for handle in pairs(handles) do handle:close() end
        end
    end)

    local function bind_handle(saved)
        local state = "open"
        local handle = { id = saved.id, header = saved.header, access = saved.access }
        local function invoke(operation, payload)
            if state ~= "open" then fail("session_handle_closed") end
            payload = payload or {}
            payload.handle_id = saved.handle_id
            return host.await("turn.storage_handle", { operation = operation, payload = payload })
        end
        function handle:read(offset, length)
            return invoke("read", { offset = offset or 0, length = length })
        end
        function handle:append(events)
            return invoke("append", { events = events })
        end
        function handle:flush() return invoke("flush") end
        function handle:close()
            if state == "closed" then return end
            invoke("close")
            state = "closed"
            handles[handle] = nil
        end
        handles[handle] = true
        return handle
    end

    function service:create(header)
        return bind_handle(host.await("turn.storage_service", { operation = "create", payload = { header = header } }))
    end
    function service:open(session_id, access, options)
        return bind_handle(host.await("turn.storage_service", { operation = "open",
            payload = { session_id = session_id, access = access, options = options } }))
    end
    function service:stat(session_id, options)
        return host.await("turn.storage_service", { operation = "stat", payload = { session_id = session_id, options = options } })
    end
    function service:list(options)
        return host.await("turn.storage_service", { operation = "list", payload = { options = options } })
    end
    function service:info() return host.await("turn.storage_info", {}) end
    function service:append_batch(events)
        return host.await("turn.storage_append_batch", { events = events })
    end
    function service:flush() return host.await("turn.storage_flush", {}) end
    function service:load_tree(session_id)
        return host.await("turn.storage_load_tree", { root_session_id = session_id })
    end
    ctx:provide("session_persistence", service)
end }
