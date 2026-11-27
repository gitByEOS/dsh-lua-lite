"""进程池故障与取消竞争使用真实 worker 验证。"""

import asyncio
from contextlib import nullcontext

from dsh_lua.host.tool_process import ToolProcesses


def request(module):
    return {"id": "probe", "name": "compute", "arguments": {},
            "executor": {"module": module, "export": "run"}}


GOOD = "return {run=function() return {state='succeeded', value={answer=42}} end}"
BAD = "return {run=function() error('预期失败') end}"
LOOP = "return {run=function() while true do end end}"


def test_worker_failure_reaps_without_replaying(tmp_path, monkeypatch):
    async def run():
        processes = []
        exchange = ToolProcesses._exchange

        async def track(self, process, payload, operation):
            processes.append(process)
            return await exchange(self, process, payload, operation)

        monkeypatch.setattr(ToolProcesses, "_exchange", track)
        pool = ToolProcesses(tmp_path, "read-only", max_parallel_tool_calls=1,
                             tool_modules={"tools.bad": BAD, "tools.good": GOOD})
        try:
            assert await pool.run(request("tools.bad"), nullcontext()) == {"state": "failed", "code": "worker_failed"}
            assert processes[0].returncode is not None
            assert await pool.run(request("tools.good"), nullcontext()) == {"state": "succeeded", "value": {"answer": 42}}
            assert processes[0].pid != processes[1].pid
            assert len(processes) == 2
        finally:
            await pool.aclose()
        assert all(process.returncode is not None for process in processes)

    asyncio.run(asyncio.wait_for(run(), 10))


def test_uncooperative_worker_timeout_reaps_process(tmp_path, monkeypatch):
    async def run():
        processes = []
        exchange = ToolProcesses._exchange
        timeout = asyncio.timeout

        async def track(self, process, payload, operation):
            processes.append(process)
            return await exchange(self, process, payload, operation)

        monkeypatch.setattr(ToolProcesses, "_exchange", track)
        deadlines = iter((10, 0.3))
        monkeypatch.setattr(asyncio, "timeout", lambda seconds: timeout(next(deadlines) if seconds == 10 else seconds))
        pool = ToolProcesses(tmp_path, "read-only", tool_modules={"tools.loop": LOOP})
        try:
            result = await pool.run(request("tools.loop"), nullcontext())
            assert result == {"state": "failed", "code": "worker_timeout"}
            assert len(processes) == 1 and processes[0].returncode is not None
        finally:
            await pool.aclose()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_cancel_during_spawn_waits_and_reaps(tmp_path, monkeypatch):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        processes = []
        spawn = asyncio.create_subprocess_exec

        async def hold(*args, **kwargs):
            process = await spawn(*args, **kwargs)
            processes.append(process)
            started.set()
            await release.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", hold)
        pool = ToolProcesses(tmp_path, "read-only", tool_modules={"tools.good": GOOD})
        task = asyncio.create_task(pool.run(request("tools.good"), nullcontext()))
        try:
            await started.wait()
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            release.set()
            assert isinstance((await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError)
            assert len(processes) == 1 and processes[0].returncode is not None
        finally:
            release.set()
            await pool.aclose()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_committed_write_timeout_reaps_before_next_call(tmp_path, monkeypatch):
    processes = []
    exchange = ToolProcesses._exchange
    timeout = asyncio.timeout

    async def track(self, process, payload, operation):
        processes.append(process)
        return await exchange(self, process, payload, operation)

    monkeypatch.setattr(ToolProcesses, "_exchange", track)

    async def scenario(name, continuation):
        processes.clear()
        deadlines = iter((10, 0.3, 10, 10))
        monkeypatch.setattr(asyncio, "timeout", lambda seconds: timeout(next(deadlines) if seconds == 10 else seconds))
        source = "return {run=function(args,api) api.await('create_file',args); " + continuation + " end}"
        pool = ToolProcesses(tmp_path, "workspace-write", max_parallel_tool_calls=1,
                             tool_modules={"tools.writer": source, "tools.good": GOOD})
        try:
            write = {"id": "write", "name": "create_file", "arguments": {"name": name, "text": "已发布"},
                     "executor": {"module": "tools.writer", "export": "run"}}
            result = await pool.run(write, nullcontext())
            assert result["state"] == "succeeded"
            assert (tmp_path / name).read_text() == "已发布"
            assert processes[0].returncode is not None
            assert await pool.run(request("tools.good"), nullcontext()) == {"state": "succeeded", "value": {"answer": 42}}
            assert len(processes) == 2 and processes[0].pid != processes[1].pid
        finally:
            await pool.aclose()

    async def run():
        await scenario("timeout", "while true do end")
        await scenario("protocol", "for index=1,3 do api.await('create_file',args) end")

    asyncio.run(asyncio.wait_for(run(), 8))


def test_close_cancels_occupied_and_waiting_calls(tmp_path, monkeypatch):
    async def run():
        entered = asyncio.Event()
        processes = []
        exchange = ToolProcesses._exchange

        async def hold(self, process, payload, operation):
            processes.append(process)
            entered.set()
            await asyncio.Future()
            return await exchange(self, process, payload, operation)

        monkeypatch.setattr(ToolProcesses, "_exchange", hold)
        pool = ToolProcesses(tmp_path, "read-only", max_parallel_tool_calls=1, tool_modules={"tools.good": GOOD})
        first = asyncio.create_task(pool.run(request("tools.good"), nullcontext()))
        await entered.wait()
        second = asyncio.create_task(pool.run(request("tools.good"), nullcontext()))
        await asyncio.sleep(0)
        await asyncio.gather(pool.aclose(), pool.aclose())
        outcomes = await asyncio.gather(first, second, return_exceptions=True)
        assert all(isinstance(outcome, asyncio.CancelledError) for outcome in outcomes)
        assert len(processes) == 1 and processes[0].returncode is not None
        assert pool.root is None
        assert await pool.run(request("tools.good"), nullcontext()) == {"state": "failed", "code": "tool_pool_closed"}

    asyncio.run(asyncio.wait_for(run(), 5))
