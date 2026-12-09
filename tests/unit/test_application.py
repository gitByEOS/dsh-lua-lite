import asyncio
import unittest

from dsh_lua import ApplicationError, ApplicationSpec, open_application


CATALOG = """
local host = require('bridge.host')
local plugin = { setup = function(ctx, config)
    local startup = host.await('start', config.label)
    ctx:provide('application', function(operation, input)
        if operation == 'config' then return config end
        if operation == 'invalid_yield' then coroutine.yield('不是宿主请求') end
        if operation == 'nested_await' then
            local child = coroutine.create(function() host.await('echo', input) end)
            local ok, err = coroutine.resume(child)
            return { ok = ok, code = err.code }
        end
        if operation == 'unwind' then
            local guard <close> = setmetatable({}, { __close = function() host.await('echo', '析构') end })
            error({ code = 'plugin_failed' }, 0)
        end
        if operation == 'version' then
            return { version = _VERSION, startup = startup, is_restricted =
                io == nil and os == nil and debug == nil and package == nil and python == nil
                and load == nil and not pcall(require, '../workspace') }
        end
        if operation == 'unknown' then return host.await('unlisted', input) end
        if operation == 'invalid' then return host.await('echo', { [2] = input }) end
        if operation == 'mixed' then return host.await('echo', { input, key = true }) end
        if operation == 'metatable' then return host.await('echo', setmetatable({}, {})) end
        if operation == 'cycle' then input.self = input; return host.await('echo', input) end
        if operation == 'nonfinite' then return host.await('echo', math.huge) end
        if operation == 'invalid_utf8' then return host.await('echo', string.char(255)) end
        if operation == 'invalid_name' then return host.await(42, input) end
        if operation == 'recover' then
            local ok, err = pcall(host.await, 'fail', input)
            return { ok = ok, code = err.code }
        end
        if operation == 'surface' then
            local ok, err = pcall(host.await, 'fail', input)
            return { ok = ok, code = err.code, error_type = err.error_type }
        end
        input.lua = { host.null, host.array(), {} }
        return host.await('echo', input)
    end)
    return function() host.await('stop', startup) end
end }
return {
    plugins = { example = plugin },
    bundles = { base = { { op = 'add', id = 'example', plugin = 'example', config = { label = 'base' } } } },
    profiles = { default = { bundles = { 'base' } } },
}
"""


def spec(operations, *, source=CATALOG, label="base"):
    return ApplicationSpec(
        catalog_source=source,
        profile="default",
        caller_overlay=[{"op": "replace", "id": "example", "plugin": "example", "config": {"label": label, "null": None, "array": [], "record": {}}}],
        host_operations=operations,
    )


async def identity(value):
    await asyncio.sleep(0)
    return value


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_vm_round_trip_and_instance_isolation(self):
        operations = {"start": identity, "echo": identity, "stop": identity}
        async with open_application(spec(operations, label="甲")) as first:
            async with open_application(spec(operations, label="乙")) as second:
                expected = {"version": "Lua 5.4", "startup": "甲", "is_restricted": True}
                self.assertEqual(await first.invoke("version", {}), expected)
                self.assertEqual(await second.invoke("version", {}), expected | {"startup": "乙"})
                self.assertEqual(await first.invoke("config", None), {"label": "甲", "null": None, "array": [], "record": {}})
                value = {"message": "你好", "null": None, "array": [], "record": {}, "values": [False, 0, 1.25]}
                self.assertEqual(await first.invoke("echo", value), value | {"lua": [None, [], {}]})
                self.assertNotIn("lua", value)
            self.assertEqual(await first.invoke("version", {}), expected)
            with self.assertRaisesRegex(ApplicationError, "application_closed"):
                await second.invoke("version", {})

    async def test_invalid_requests_do_not_dispatch(self):
        calls = []

        async def echo(value):
            calls.append(value)
            return object()

        async def fail(_):
            raise RuntimeError("宿主私有错误")

        async with open_application(spec({"start": identity, "stop": identity, "echo": echo, "fail": fail})) as app:
            with self.assertRaisesRegex(ApplicationError, "host_operation_denied"):
                await app.invoke("unknown", {})
            for operation in ("invalid", "mixed", "metatable", "cycle", "nonfinite", "invalid_utf8", "invalid_name"):
                with self.subTest(operation=operation), self.assertRaisesRegex(ApplicationError, "invalid_host_request"):
                    await app.invoke(operation, {})
            for value in (object(), float("nan"), 2**63, {1: "非法键"}, "\ud800"):
                with self.subTest(value=value), self.assertRaisesRegex(ApplicationError, "invalid_value"):
                    await app.invoke("echo", value)
            self.assertEqual(calls, [])
            with self.assertRaisesRegex(ApplicationError, "invalid_host_result"):
                await app.invoke("echo", {})
            self.assertEqual(calls, [{"lua": [None, [], {}]}])
            self.assertEqual(await app.invoke("recover", {}), {"ok": False, "code": "host_operation_failed"})

    async def test_ac_tl_029(self):
        async def fail(value):
            if value == "known":
                raise ApplicationError("file_not_available")
            raise RuntimeError("sk-secret-value")

        async with open_application(spec({"start": identity, "stop": identity, "fail": fail})) as app:
            known = await app.invoke("surface", "known")
            unknown = await app.invoke("surface", "unknown")
        self.assertEqual(known, {"ok": False, "code": "file_not_available"})
        self.assertEqual(unknown, {
            "ok": False, "code": "host_operation_failed", "error_type": "RuntimeError",
        })
        self.assertNotIn("sk-secret", str(unknown))

    async def test_only_driven_coroutine_can_request_host_io(self):
        seen = []

        async def echo(value):
            seen.append(value)
            await asyncio.sleep(0)
            return value

        async with open_application(spec({"start": identity, "stop": identity, "echo": echo})) as app:
            with self.assertRaisesRegex(ApplicationError, "invalid_lua_yield"):
                await app.invoke("invalid_yield", {})
            self.assertEqual(await app.invoke("nested_await", {}), {"ok": False, "code": "invalid_host_request"})
            self.assertEqual(seen, [])
            with self.assertRaisesRegex(ApplicationError, "plugin_failed"):
                await app.invoke("unwind", {})
            self.assertEqual(seen, ["析构"])
            self.assertEqual((await app.invoke("version", {}))["version"], "Lua 5.4")

    async def test_open_failure_releases_registered_effects(self):
        seen = []

        async def record(value):
            await asyncio.sleep(0)
            seen.append(value)
            return value

        missing = CATALOG.replace("ctx:provide('application',", "ctx:provide('wrong_service',")
        with self.assertRaisesRegex(ApplicationError, "application_service_missing"):
            async with open_application(spec({"start": record, "stop": record}, source=missing, label="回收")):
                self.fail("缺少应用服务不能就绪")
        self.assertEqual(seen, ["回收", "回收"])

        failing = """
local host = require('bridge.host')
return {
    plugins = { example = { setup = function(ctx)
        ctx:effect(function() return function() host.await('stop', '回收失败前的效果') end end)
        host.await('unlisted', host.null)
    end } },
    bundles = { base = { { op = 'add', id = 'example', plugin = 'example' } } },
    profiles = { default = { bundles = { 'base' } } },
}
"""
        with self.assertRaisesRegex(ApplicationError, "assembly_activation_failed") as issue:
            async with open_application(spec({"stop": record}, source=failing)):
                self.fail("启动失败不能就绪")
        self.assertIn("host_operation_denied", str(issue.exception.details))
        self.assertEqual(seen[-1], "回收失败前的效果")

    async def test_close_stops_admission_drains_and_releases_once(self):
        started, finish = asyncio.Event(), asyncio.Event()
        seen = []

        async def echo(value):
            started.set()
            await finish.wait()
            seen.append("调用完成")
            return value

        async def stop(value):
            await asyncio.sleep(0)
            seen.append("清理完成")
            return value

        async with open_application(spec({"start": identity, "echo": echo, "stop": stop})) as app:
            running = asyncio.create_task(app.invoke("echo", {}))
            await started.wait()
            close = asyncio.create_task(app.aclose())
            await asyncio.sleep(0)
            with self.assertRaisesRegex(ApplicationError, "application_closed"):
                await app.invoke("version", {})
            close.cancel()
            await asyncio.sleep(0)
            self.assertFalse(close.done())
            finish.set()
            self.assertEqual(await running, {"lua": [None, [], {}]})
            with self.assertRaises(asyncio.CancelledError):
                await close
        self.assertEqual(seen, ["调用完成", "清理完成"])

    async def test_two_calls_overlap_and_cancelled_waiter_keeps_its_driver(self):
        entered, finish = asyncio.Event(), asyncio.Event()
        seen = []

        async def echo(value):
            seen.append(value["name"])
            if value["name"] == "first":
                entered.set()
                await finish.wait()
            return value

        async with open_application(spec({"start": identity, "stop": identity, "echo": echo})) as app:
            first = asyncio.create_task(app.invoke("echo", {"name": "first"}))
            await entered.wait()
            first.cancel()
            try:
                self.assertEqual((await app.invoke("echo", {"name": "second"}))["name"], "second")
                self.assertFalse(first.done())
            finally:
                finish.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
        self.assertEqual(seen, ["first", "second"])

    async def test_adapter_cannot_close_its_own_application(self):
        async def echo(_):
            with self.assertRaisesRegex(ApplicationError, "application_reentrant"):
                await asyncio.create_task(app.aclose())
            return True

        async with open_application(spec({"start": identity, "stop": identity, "echo": echo})) as app:
            self.assertTrue(await app.invoke("echo", {}))

    async def test_cancel_open_drives_setup_and_then_cleanup(self):
        suspended, finish = asyncio.Event(), asyncio.Event()
        seen = []

        async def start(value):
            suspended.set()
            await finish.wait()
            seen.append("启动完成")
            return value

        async def stop(value):
            await asyncio.sleep(0)
            seen.append("清理完成")
            return value

        async def open_then_fail():
            async with open_application(spec({"start": start, "stop": stop})):
                self.fail("已取消的打开不能交付应用")

        opening = asyncio.create_task(open_then_fail())
        await suspended.wait()
        opening.cancel()
        await asyncio.sleep(0)
        self.assertFalse(opening.done())
        finish.set()
        with self.assertRaises(asyncio.CancelledError):
            await opening
        self.assertEqual(seen, ["启动完成", "清理完成"])

    async def test_application_failure_does_not_hide_cleanup_failure(self):
        async def stop(_):
            raise RuntimeError("清理失败")

        missing = CATALOG.replace("ctx:provide('application',", "ctx:provide('wrong_service',")
        with self.assertRaises(ExceptionGroup) as errors:
            async with open_application(spec({"start": identity, "stop": stop}, source=missing)):
                self.fail("缺少应用服务不能就绪")
        self.assertEqual([error.code for error in errors.exception.exceptions], [
            "application_service_missing", "assembly_close_failed",
        ])

    async def test_close_reports_cleanup_failure_without_reentry(self):
        seen = []

        async def stop(value):
            seen.append(value)
            raise RuntimeError("清理失败")

        with self.assertRaisesRegex(ApplicationError, "assembly_close_failed"):
            async with open_application(spec({"start": identity, "stop": stop})) as app:
                with self.assertRaisesRegex(ApplicationError, "assembly_close_failed"):
                    await app.aclose()
                with self.assertRaisesRegex(ApplicationError, "application_closed"):
                    await app.invoke("version", {})
        self.assertEqual(seen, ["base"])
