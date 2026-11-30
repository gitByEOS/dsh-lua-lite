"""通过可信装配核验正式持久服务与逐会话句柄，不以method存在替代行为。"""

import asyncio
from functools import wraps

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application


CATALOG = """
local host = require('bridge.host')
local Values = require('cordis.values')
local probe = { inject = { session_persistence = true }, setup = function(ctx)
    local persistence, handles = ctx.session_persistence, {}
    ctx:provide('application', function(operation, input)
        if operation == 'methods' then
            local result = {}
            for _, name in ipairs({ 'create', 'open', 'stat', 'list', 'flush' }) do
                result[name] = type(persistence[name])
            end
            return result
        end
        if operation == 'create' then handles[input.key] = persistence:create(input.header); return true end
        if operation == 'open' then
            handles[input.key] = persistence:open(input.session_id, input.access, input.options)
            return { id = handles[input.key].id, access = handles[input.key].access }
        end
        if operation == 'stat' then return persistence:stat(input.session_id, input.options) end
        if operation == 'list' then return persistence:list(input.options) end
        if operation == 'flush' then persistence:flush(); return true end
        local handle = assert(handles[input.key], '测试句柄不存在')
        if operation == 'append' then return handle:append(input.events) end
        if operation == 'read' then return handle:read(input.offset, input.length) end
        if operation == 'close' then handle:close(); return true end
        if operation == 'handle_flush' then handle:flush(); return true end
        if operation == 'mutate_header' then handle.header.permission_mode = 'workspace-write'; return handle.header end
        error({ code = 'unknown_application_operation' }, 0)
    end)
end }
return {
    plugins = { persistence = require('plugins.session_persistence'), probe = probe },
    profiles = { default = { bundles = {}, overlay = {
        { op = 'add', id = 'persistence', plugin = 'persistence' },
        { op = 'add', id = 'application', plugin = 'probe' },
    } } }, bundles = {},
}
"""


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


def spec(home):
    return ApplicationSpec(project_home=home, profile="default", catalog_source=CATALOG)


def header():
    return {"session_id": "service-root", "root_session_id": "service-root", "depth": 0,
            "permission_mode": "read-only"}


def event():
    return {"kind": "service-record", "session_id": "service-root", "root_session_id": "service-root",
            "turn_id": "service-turn", "time": 1, "elapsed_ms": 0, "seq": 1, "text": "逐会话原文"}


@bounded
async def test_runtime_consumes_standard_session_handles_and_closes_them(tmp_path):
    source = """
local catalog = require('profiles.backend')
catalog.plugins['observe-persistence'] = { inject = { session_persistence = true }, setup = function(ctx)
    local storage = ctx.session_persistence
    local create, open = storage.create, storage.open
    local function track(handle)
        for _, name in ipairs({ 'read', 'append', 'flush', 'close' }) do
            local operation = handle[name]
            handle[name] = function(self, ...)
                require('bridge.host').await('handle_used', name)
                return operation(self, ...)
            end
        end
        return handle
    end
    storage.create = function(_, header)
        require('bridge.host').await('handle_used', 'create')
        return track(create(storage, header))
    end
    storage.open = function(_, id, access, options)
        require('bridge.host').await('handle_used', 'open')
        return track(open(storage, id, access, options))
    end
end }
return catalog
"""
    used = []
    async def note(name):
        used.append(name)
    async def model(_):
        yield "真实句柄驱动"
    home = tmp_path / "home"
    settings = ApplicationSpec(project_home=home, catalog_source=source, model_transport=model,
        caller_overlay=[{"op": "add", "id": "observe-persistence", "plugin": "observe-persistence",
                         "before": "session"}], host_operations={"handle_used": note})
    async with open_application(settings) as app:
        root = await app.start_turn(RunInput("写句柄"))
        await root.result()
    assert all(name in used for name in ("create", "append", "flush", "close"))
    used.clear()
    async with open_application(settings) as app:
        root = await app.start_turn(RunInput("恢复句柄", session_id=root.session_id))
        await root.result()
    assert all(name in used for name in ("open", "read", "append", "flush", "close"))


@bounded
async def test_persistence_service_exposes_frozen_contract(tmp_path):
    async with open_application(spec(tmp_path / "home")) as app:
        methods = await app.invoke("methods", {})
        assert methods == dict.fromkeys(("create", "open", "stat", "list", "flush"), "function")


@bounded
async def test_persistence_handles_append_read_flush_and_release_claim(tmp_path):
    home = tmp_path / "home"
    async with open_application(spec(home)) as app:
        assert await app.invoke("create", {"key": "writer", "header": header()})
        await app.invoke("append", {"key": "writer", "events": [event()]})
        await app.invoke("handle_flush", {"key": "writer"})
        saved = await app.invoke("read", {"key": "writer", "offset": 0, "length": 1})
        assert len(saved["events"]) == 1 and saved["events"][0]["text"] == "逐会话原文"
        stored = await app.invoke("stat", {"session_id": "service-root"})
        assert stored["header"]["session_id"] == "service-root" and stored["event_count"] == 1
        assert len(await app.invoke("list", {})) == 1
        await app.invoke("mutate_header", {"key": "writer"})
        assert (await app.invoke("stat", {"session_id": "service-root"}))["header"]["permission_mode"] == "read-only"
        with pytest.raises(ApplicationError):
            await app.invoke("open", {"key": "duplicate", "session_id": "service-root", "access": "write"})
        await app.invoke("close", {"key": "writer"})
        await app.invoke("close", {"key": "writer"})
        with pytest.raises(ApplicationError, match="session_handle_closed"):
            await app.invoke("read", {"key": "writer", "offset": 0})
        await app.invoke("open", {"key": "next-writer", "session_id": "service-root", "access": "write"})
        await app.invoke("close", {"key": "next-writer"})
    async with open_application(spec(home)) as reader:
        await reader.invoke("open", {"key": "read", "session_id": "service-root", "access": "read"})
        assert (await reader.invoke("read", {"key": "read", "offset": 0}))["events"] == saved["events"]
        with pytest.raises(ApplicationError, match="session_read_only"):
            await reader.invoke("append", {"key": "read", "events": [event()]})
        with pytest.raises(ApplicationError, match="session_read_only"):
            await reader.invoke("handle_flush", {"key": "read"})
        await reader.invoke("close", {"key": "read"})


@bounded
async def test_readonly_service_open_stat_list_do_not_register_unknown_project(tmp_path):
    home = tmp_path / "unknown-home"
    async with open_application(spec(home)) as app:
        assert await app.invoke("list", {}) == []
        assert await app.invoke("stat", {"session_id": "missing"}) is None
        with pytest.raises(ApplicationError, match="session_not_found"):
            await app.invoke("open", {"key": "read", "session_id": "missing", "access": "read"})
    assert not home.exists()


@bounded
async def test_handle_close_releases_project_writer_before_application_close(tmp_path):
    home = tmp_path / "home"
    async with open_application(spec(home)) as first:
        await first.invoke("create", {"key": "writer", "header": header()})
        await first.invoke("append", {"key": "writer", "events": [event()]})
        async with open_application(spec(home)) as second:
            with pytest.raises(ApplicationError, match="project_in_use"):
                await second.invoke("open", {"key": "blocked", "session_id": "service-root", "access": "write"})
            await first.invoke("close", {"key": "writer"})
            opened = await second.invoke("open", {"key": "writer", "session_id": "service-root", "access": "write"})
            assert opened == {"id": "service-root", "access": "write"}
            await second.invoke("close", {"key": "writer"})


@bounded
async def test_rejected_create_does_not_retain_unclaimed_project_write_lock(tmp_path):
    home = tmp_path / "home"
    async with open_application(spec(home)) as original:
        await original.invoke("create", {"key": "first", "header": header()})
        await original.invoke("close", {"key": "first"})
        async with open_application(spec(home)) as rejected:
            with pytest.raises(ApplicationError, match="session_already_exists"):
                await rejected.invoke("create", {"key": "duplicate", "header": header()})
            await original.invoke("open", {"key": "writer", "session_id": "service-root", "access": "write"})
            await original.invoke("close", {"key": "writer"})


@bounded
async def test_service_read_handle_coexists_with_live_writer_and_preserves_prefix(tmp_path):
    home = tmp_path / "home"
    async with open_application(spec(home)) as writer, open_application(spec(home)) as reader:
        await writer.invoke("create", {"key": "writer", "header": header()})
        await writer.invoke("append", {"key": "writer", "events": [event()]})
        await reader.invoke("open", {"key": "read", "session_id": "service-root", "access": "read"})
        before = await reader.invoke("read", {"key": "read", "offset": 0})
        later = {**event(), "seq": 2, "text": "后续前缀"}
        await writer.invoke("append", {"key": "writer", "events": [later]})
        after = await reader.invoke("read", {"key": "read", "offset": 0})
        assert after["events"][:1] == before["events"] and len(after["events"]) == 2
        assert after["events"][-1]["text"] == "后续前缀"
        await reader.invoke("close", {"key": "read"})
        await writer.invoke("close", {"key": "writer"})
