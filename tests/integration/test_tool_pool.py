"""安装版常驻 worker 的容量、隔离与取消契约。"""

import asyncio
from contextlib import nullcontext
from functools import wraps
import hashlib

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.host.tool_process import ToolProcesses


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


def calls(*names):
    return {"kind": "tool_calls", "calls": [
        {"id": name, "name": "preview_text", "arguments": {"name": name}}
        for name in names
    ]}


def request(name="probe.txt", *, operation="preview_text", arguments=None):
    exports = {"preview_text": "preview", "edit_file": "edit", "read_file": "read"}
    return {"id": name, "name": operation, "arguments": arguments or {"name": name},
            "executor": {"module": "tools.workspace", "export": exports[operation]}}


async def rolling(workspace, monkeypatch, capacity, total, *, is_default=False):
    entered, advanced = asyncio.Event(), asyncio.Event()
    release = {f"file_{index}": asyncio.Event() for index in range(total)}
    running, pids, model_requests = [], set(), []
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        pids.add(process.pid)
        return await exchange(self, process, payload, operation)

    async def hold(self, operation, arguments):
        name = arguments["name"]
        running.append(name)
        if len(running) == capacity:
            entered.set()
        if len(running) == capacity + 1:
            advanced.set()
        await release[name].wait()
        return self.capability(operation, arguments)

    async def model(payload):
        model_requests.append(payload)
        if len(model_requests) == 1:
            yield calls(*release)
        else:
            yield "全部完成"

    for name in release:
        (workspace / name).write_text(name)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    options = {} if is_default else {"max_parallel_tool_calls": capacity}
    async with open_application(ApplicationSpec(model_transport=model, workspace=workspace, **options)) as app:
        handle = await app.start_turn(RunInput("并行读取"))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            assert len(running) == capacity
            assert len(pids) == capacity
            release[running[0]].set()
            await asyncio.wait_for(advanced.wait(), 5)
            assert len(running) == capacity + 1
            assert sum(event.is_set() for event in release.values()) == 1
        finally:
            for event in release.values():
                event.set()
        assert (await handle.result())["state"] == "succeeded"
    assert len(pids) == capacity
    results = [message for message in model_requests[-1]["messages"] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in results] == list(release)


@bounded
async def test_ac_tl_014(tmp_path, monkeypatch):
    await rolling(tmp_path, monkeypatch, 10, 11, is_default=True)


@bounded
async def test_ac_tl_015(tmp_path, monkeypatch):
    await rolling(tmp_path, monkeypatch, 1, 2)


@bounded
async def test_ac_tl_016(tmp_path, monkeypatch):
    entered = {name: asyncio.Event() for name in ("before", "write", "after")}
    release = {name: asyncio.Event() for name in entered}
    started, model_requests = [], []
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        started.append(payload["id"])
        return await exchange(self, process, payload, operation)

    async def hold(self, operation, arguments):
        name = arguments["name"]
        entered[name].set()
        await release[name].wait()
        return self.capability(operation, arguments)

    async def model(payload):
        model_requests.append(payload)
        if len(model_requests) == 1:
            batch = calls("before", "write", "after")
            batch["calls"][1].update(name="create_file", arguments={"name": "write", "text": "写屏障"})
            yield batch
        else:
            yield "已完成"

    for name in ("before", "after"):
        (tmp_path / name).write_text(name)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    async with open_application(ApplicationSpec(
        model_transport=model, workspace=tmp_path, permission_mode="workspace-write",
    )) as app:
        handle = await app.start_turn(RunInput("读取、写入、再读取"))
        try:
            await asyncio.wait_for(entered["before"].wait(), 3)
            assert started == ["before"]
            release["before"].set()
            await asyncio.wait_for(entered["write"].wait(), 3)
            assert started == ["before", "write"]
            release["write"].set()
            await asyncio.wait_for(entered["after"].wait(), 3)
        finally:
            for event in release.values():
                event.set()
        assert (await handle.result())["state"] == "succeeded"
    assert (tmp_path / "write").read_text() == "写屏障"


STATE_MODULE = """
local count = 0
local dependency = require('tools.counter')
return { preview = function()
    count = count + 1
    return { state = 'succeeded', value = { count = count, dependency = dependency.next() } }
end }
"""
COUNTER_MODULE = """
local count = 0
return { next = function() count = count + 1; return count end }
"""


@bounded
async def test_ac_tl_017(tmp_path, monkeypatch):
    processes = []
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        processes.append(process)
        return await exchange(self, process, payload, operation)

    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    pool = ToolProcesses(tmp_path, "read-only", max_parallel_tool_calls=1, tool_modules={
        "tools.workspace": STATE_MODULE, "tools.counter": COUNTER_MODULE,
    })
    try:
        for index in range(3):
            result = await pool.run(request(f"probe_{index}"), nullcontext())
            assert result == {"state": "succeeded", "value": {"count": 1, "dependency": 1}}
            assert processes[-1].returncode is None
        assert len({process.pid for process in processes}) == 1
    finally:
        await pool.aclose()
        await pool.aclose()
    assert all(process.returncode is not None for process in processes)
    assert pool.root is None


def constant_module(value):
    return "return { preview = function() return { state = 'succeeded', value = { text = '" + value + "' } } end }"


@bounded
async def test_ac_tl_018(tmp_path):
    source = {"tools.workspace": constant_module("应用甲")}
    models = []

    def model():
        requests = []
        models.append(requests)

        async def respond(payload):
            requests.append(payload)
            if not any(message["role"] == "tool" for message in payload["messages"]):
                yield calls("probe")
            else:
                yield payload["messages"][-1]["result"]["value"]["text"]
        return respond

    async with open_application(ApplicationSpec(
        workspace=tmp_path, model_transport=model(), tool_modules=source,
    )) as first:
        source["tools.workspace"] = constant_module("应用乙")
        async with open_application(ApplicationSpec(
            workspace=tmp_path, model_transport=model(), tool_modules=source,
        )) as second:
            source["tools.workspace"] = constant_module("不应读取")
            for app, expected in ((first, "应用甲"), (second, "应用乙"), (first, "应用甲")):
                result = await (await app.start_turn(RunInput("源码快照"))).result()
                assert result["state"] == "succeeded"
                assert result["text"] == expected
    assert [len(items) for items in models] == [4, 2]


@bounded
async def test_ac_tl_019(tmp_path, monkeypatch):
    entered = {name: asyncio.Event() for name in ("cancel", "keep")}
    release = asyncio.Event()
    processes = {}
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        processes[payload["id"]] = process
        return await exchange(self, process, payload, operation)

    async def hold(self, operation, arguments):
        name = arguments["name"]
        entered[name].set()
        if name == "cancel":
            await asyncio.Future()
        await release.wait()
        return self.capability(operation, arguments)

    async def model(payload):
        if any(message["role"] == "tool" for message in payload["messages"]):
            yield "另一轮完成"
        else:
            yield calls(payload["messages"][0]["text"])

    for name in entered:
        (tmp_path / name).write_text(name)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    async with open_application(ApplicationSpec(
        model_transport=model, workspace=tmp_path, max_parallel_tool_calls=2,
    )) as app:
        cancelled = await app.start_turn(RunInput("cancel"))
        kept = await app.start_turn(RunInput("keep"))
        try:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered.values())), 5)
            assert processes["cancel"].pid != processes["keep"].pid
            assert await app.cancel_turn(cancelled.session_id, cancelled.turn_id)
            assert (await cancelled.result())["state"] == "cancelled"
            assert processes["cancel"].returncode is not None
            assert processes["keep"].returncode is None
        finally:
            release.set()
        assert (await kept.result())["state"] == "succeeded"
        frames = [frame async for frame in kept.frames()]
        results = [frame for frame in frames if frame["kind"] == "tool_result"]
        assert len(results) == 1 and results[0]["result"]["state"] == "succeeded"
    assert processes["keep"].returncode is not None


@bounded
async def test_ac_tl_020(tmp_path, monkeypatch):
    target = tmp_path / "edit.txt"
    target.write_text("原文")
    arguments = {"name": "edit.txt", "old_text": "原文", "new_text": "新文",
                 "expected_sha256": hashlib.sha256("原文".encode()).hexdigest()}
    pool = ToolProcesses(tmp_path, "workspace-write", max_parallel_tool_calls=1)
    try:
        assert pool.max_parallel_tool_calls == 1
        assert (await pool.run(request("edit.txt", operation="read_file"), nullcontext()))["state"] == "succeeded"
        assert (await pool.run(request("edit.txt", operation="edit_file", arguments=arguments), nullcontext()))["state"] == "succeeded"
    finally:
        await pool.aclose()

    class CapabilityGate:
        def __init__(self):
            self.slot = asyncio.Semaphore(1)
            self.waiting = asyncio.Event()
            self.attempts = self.active = self.peak = 0

        async def __aenter__(self):
            self.attempts += 1
            if self.attempts == 2:
                self.waiting.set()
            await self.slot.acquire()
            self.active += 1
            self.peak = max(self.peak, self.active)

        async def __aexit__(self, *_):
            self.active -= 1
            self.slot.release()

    gate, entered, release = CapabilityGate(), asyncio.Event(), asyncio.Event()
    observed, pids = [], set()
    apply, exchange = ToolProcesses.apply, ToolProcesses._exchange

    async def hold(self, operation, payload):
        assert gate.active == 1
        observed.append(operation)
        if payload["name"] == "first":
            entered.set()
            await release.wait()
        return await apply(self, operation, payload)

    async def track(self, process, payload, operation):
        pids.add(process.pid)
        return await exchange(self, process, payload, operation)

    for name in ("first", "second"):
        (tmp_path / name).write_text(name)
    target.write_text("原文")
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    pool = ToolProcesses(tmp_path, "workspace-write", max_parallel_tool_calls=2)
    pool.capability_slots = gate
    jobs = []
    try:
        jobs.append(asyncio.create_task(pool.run(request("first"), nullcontext())))
        await asyncio.wait_for(entered.wait(), 3)
        jobs.append(asyncio.create_task(pool.run(request("second"), nullcontext())))
        await asyncio.wait_for(gate.waiting.wait(), 3)
        assert len(pids) == 2 and observed == ["preview_text"]
        assert not any(job.done() for job in jobs)
        release.set()
        assert all(result["state"] == "succeeded" for result in await asyncio.gather(*jobs))
        assert (await pool.run(request("edit.txt", operation="edit_file", arguments=arguments), nullcontext()))["state"] == "succeeded"
        assert observed[-2:] == ["read_file", "replace_file"]
        assert gate.peak == 1 and gate.active == 0
        assert target.read_text() == "新文"
    finally:
        release.set()
        await pool.aclose()
        await asyncio.gather(*jobs, return_exceptions=True)


@pytest.mark.parametrize("count", [64, 65])
@bounded
async def test_ac_tl_021(tmp_path, monkeypatch, count):
    dispatched, requests = [], []
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        dispatched.append(payload["id"])
        return await exchange(self, process, payload, operation)

    async def model(payload):
        requests.append(payload)
        if len(requests) == 1:
            yield calls(*(f"call_{index}" for index in range(count)))
        else:
            yield "预算内完成"

    for index in range(count):
        (tmp_path / f"call_{index}").write_text("预算内读取")
    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
        result = await (await app.start_turn(RunInput("批次预算"))).result()
    if count == 64:
        assert result["state"] == "succeeded"
        assert len(dispatched) == 64 and len(requests) == 2
        outputs = [message for message in requests[-1]["messages"] if message["role"] == "tool"]
        assert [message["tool_call_id"] for message in outputs] == [f"call_{index}" for index in range(count)]
    else:
        assert result["state"] == "failed" and result["code"] == "tool_batch_limit"
        assert dispatched == [] and len(requests) == 1


@bounded
async def test_ac_tl_022(tmp_path, monkeypatch):
    dispatched = []
    exchange = ToolProcesses._exchange

    async def track(self, process, payload, operation):
        dispatched.append(payload["id"])
        return await exchange(self, process, payload, operation)

    async def model(_):
        batch = calls("first", "second", "first")
        yield batch

    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
        result = await (await app.start_turn(RunInput("重复ID整批拒绝"))).result()
    assert result["state"] == "failed" and result["code"] == "invalid_tool_call"
    assert dispatched == []


@pytest.mark.parametrize("value", [0, -1, True, False, 1.5, "2", None, 2**63])
@bounded
async def test_ac_tl_023(tmp_path, value):
    with pytest.raises(ApplicationError) as error:
        async with open_application(ApplicationSpec(
            workspace=tmp_path / "不存在", max_parallel_tool_calls=value,
        )):
            raise AssertionError("非法容量不应创建应用")
    assert error.value.code == "invalid_max_parallel_tool_calls"
    with pytest.raises(ApplicationError) as error:
        ToolProcesses(tmp_path / "不存在", "read-only", max_parallel_tool_calls=value)
    assert error.value.code == "invalid_max_parallel_tool_calls"


@pytest.mark.parametrize("modules", [
    None, [], {"tools/evil": "return {}"}, {"tools..evil": "return {}"},
    {"tools.evil.lua": ""}, {"tools.9evil": "return {}"}, {"other.probe": "return {}"},
    {"tools.probe": ""}, {"tools.probe": "\ud800"}, {"tools.probe": b"return {}"},
])
@bounded
async def test_ac_tl_024(tmp_path, modules):
    # None 是 ToolProcesses 的默认值；公开 ApplicationSpec 只接受映射。
    with pytest.raises(ApplicationError) as error:
        async with open_application(ApplicationSpec(workspace=tmp_path, tool_modules=modules)):
            raise AssertionError("非法模块不应创建应用")
    assert error.value.code == "invalid_tool_modules"
    if modules is not None:
        with pytest.raises(ApplicationError) as error:
            ToolProcesses(tmp_path, "read-only", tool_modules=modules)
        assert error.value.code == "invalid_tool_modules"


COMPUTE_CATALOG = """
local catalog = require('profiles.backend')
catalog.plugins.probe = { inject = { tools = true }, setup = function(ctx)
    ctx.tools:register(ctx, { name = 'compute_probe', description = '纯计算探针',
        input_schema = { type = 'object' }, executor = { module = 'tools.probe', export = 'run' } })
end }
catalog.plugins.allow = { setup = function(ctx)
    ctx:provide('permission_policy', function() return 'allow' end)
end }
return catalog
"""


@bounded
async def test_ac_tl_025(tmp_path):
    source = """
return { run = function(arguments, api)
    if arguments.read then return api.await('read_file', { name = 'private.txt' }) end
    return { state = 'succeeded', value = { answer = 42 } }
end }
"""
    (tmp_path / "private.txt").write_text("不应越权")
    overlay = [{"op": "add", "id": "compute-probe", "plugin": "probe"},
               {"op": "replace", "id": "permission-policy", "plugin": "allow"}]
    for is_allowed, is_read in ((False, False), (True, False), (True, True)):
        requests = []

        async def model(payload):
            requests.append(payload)
            if len(requests) == 1:
                assert any(tool["name"] == "compute_probe" for tool in payload["tools"])
                yield {"kind": "tool_calls", "calls": [{"id": "compute", "name": "compute_probe", "arguments": {"read": is_read}}]}
            else:
                result = payload["messages"][-1]["result"]
                if not is_allowed:
                    assert result == {"state": "failed", "code": "permission_denied"}
                elif is_read:
                    assert result["state"] == "failed"
                else:
                    assert result == {"state": "succeeded", "value": {"answer": 42}}
                yield "完成"

        async with open_application(ApplicationSpec(
            catalog_source=COMPUTE_CATALOG, caller_overlay=overlay if is_allowed else overlay[:1], workspace=tmp_path,
            model_transport=model, tool_modules={"tools.probe": source},
        )) as app:
            result = await (await app.start_turn(RunInput("纯计算不能取得文件能力"))).result()
            assert result["state"] == "succeeded"
        assert len(requests) == 2
