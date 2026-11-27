"""懒启动的常驻进程池；租约只拥有一个调用。"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys

import lupa

from dsh_lua.api import ApplicationError
from dsh_lua.host.tool_ipc import FRAME_LIMIT, packet, unpack


ROOT = Path(__file__).resolve().parents[2]


async def settle(task):
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancellation = error
        except Exception:
            break
    result = task.result()
    if cancellation is not None:
        raise cancellation
    return result


async def reap(process):
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await settle(asyncio.create_task(process.communicate()))


class ToolPool:
    def __init__(self, capacity, modules):
        self.slots = asyncio.Semaphore(capacity)
        self.modules = modules
        self._idle = []
        self._processes = set()
        self._is_closed = False

    async def _spawn(self):
        paths = [str(ROOT), str(Path(lupa.__file__).resolve().parents[1])]
        boot = "import sys; sys.path.extend(sys.argv[1:]); from dsh_lua.host.tool_worker import main; main()"
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-c", boot, *paths, env={}, cwd="/",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=FRAME_LIMIT,
        ))
        process = None
        try:
            process = await asyncio.shield(spawning)
            process.stdin.write(packet({"kind": "initialize", "modules": dict(self.modules)}))
            await process.stdin.drain()
            if unpack(await process.stdout.readline()) != {"kind": "ready"}:
                raise ValueError("工具进程未就绪")
            self._processes.add(process)
            return process
        except BaseException:
            if process is None:
                try:
                    await settle(spawning)
                finally:
                    if spawning.done() and not spawning.cancelled() and spawning.exception() is None:
                        await reap(spawning.result())
            else:
                await reap(process)
            raise

    async def _take(self):
        while self._idle:
            process = self._idle.pop()
            if process.returncode is None:
                return process
            self._processes.discard(process)
            await reap(process)
        return await self._spawn()

    @asynccontextmanager
    async def lease(self):
        if self._is_closed:
            raise ApplicationError("tool_pool_closed")
        async with self.slots:
            if self._is_closed:
                raise ApplicationError("tool_pool_closed")
            async with asyncio.timeout(10):
                process = await self._take()
            is_reusable = False
            try:
                yield process
                is_reusable = asyncio.current_task().cancelling() == 0 and process.returncode is None
            finally:
                if is_reusable and not self._is_closed:
                    self._idle.append(process)
                else:
                    self._processes.discard(process)
                    await reap(process)

    async def aclose(self):
        self._is_closed = True
        processes = tuple(self._processes)
        self._idle.clear()
        self._processes.clear()
        if processes:
            await asyncio.gather(*(reap(process) for process in processes))
