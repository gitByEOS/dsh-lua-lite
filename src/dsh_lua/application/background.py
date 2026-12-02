"""应用持有的独立Lua驱动；不维护任务业务状态或参与树完成水位。"""

import asyncio
from uuid import uuid4

from dsh_lua.api import ApplicationError


class BackgroundTasks:
    def __init__(self):
        self._tasks = {}
        self._state = "open"
        self._close_task = None

    def start(self, operation):
        if self._state != "open":
            operation.close()
            raise ApplicationError("application_closed")
        token = uuid4().hex
        task = asyncio.create_task(operation)
        self._tasks[token] = task
        task.add_done_callback(self._observed)
        return {"token": token}

    @staticmethod
    def _observed(task):
        if not task.cancelled():
            task.exception()

    def _require(self, token):
        if type(token) is not str or not token:
            raise ApplicationError("background_not_found")
        task = self._tasks.get(token)
        if task is None:
            raise ApplicationError("background_not_found")
        return task

    async def wait(self, token, timeout_ms=None):
        task = self._require(token)
        if timeout_ms is not None and (type(timeout_ms) is not int or timeout_ms < 0):
            raise ApplicationError("invalid_background_timeout")
        if not task.done():
            timeout = None if timeout_ms is None else timeout_ms / 1000
            done, _ = await asyncio.wait((task,), timeout=timeout)
            if not done:
                return {"state": "running"}
        if task.cancelled():
            return {"state": "failed", "code": "background_cancelled"}
        error = task.exception()
        if error is not None:
            return {"state": "failed", "code": getattr(error, "code", "background_failed")}
        return {"state": "done"}

    def cancel(self, token):
        task = self._require(token)
        if task.done() or task.cancelling():
            return False
        task.cancel()
        return True

    def stop_accepting(self):
        self._state = "closing"

    async def _close(self):
        self.stop_accepting()
        tasks = tuple(self._tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=5)
            if pending:
                raise ApplicationError("background_cleanup_failed")
        self._tasks.clear()
        self._state = "closed"

    async def aclose(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await asyncio.shield(self._close_task)
