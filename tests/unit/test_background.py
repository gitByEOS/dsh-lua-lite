"""独立驱动资源不承担Job业务判定。"""

import asyncio
import unittest

from dsh_lua.api import ApplicationError
from dsh_lua.application.background import BackgroundTasks


class BackgroundTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_timeout_does_not_cancel_execution(self):
        tasks = BackgroundTasks()
        reached, release = asyncio.Event(), asyncio.Event()

        async def execute():
            reached.set()
            await release.wait()

        token = tasks.start(execute())["token"]
        await reached.wait()
        self.assertEqual(await tasks.wait(token, 0), {"state": "running"})
        release.set()
        self.assertEqual(await tasks.wait(token), {"state": "done"})
        await tasks.aclose()

    async def test_cancel_and_close_reclaim_independent_drivers(self):
        tasks = BackgroundTasks()
        reached, stopped = asyncio.Event(), asyncio.Event()

        async def execute():
            reached.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        token = tasks.start(execute())["token"]
        await reached.wait()
        self.assertTrue(tasks.cancel(token))
        self.assertFalse(tasks.cancel(token))
        self.assertEqual(await tasks.wait(token), {"state": "failed", "code": "background_cancelled"})
        self.assertTrue(stopped.is_set())
        await tasks.aclose()
        await tasks.aclose()
        with self.assertRaisesRegex(ApplicationError, "application_closed"):
            tasks.start(execute())

    async def test_failure_is_observed_without_changing_business_state(self):
        tasks = BackgroundTasks()

        async def execute():
            raise ApplicationError("producer_failed")

        token = tasks.start(execute())["token"]
        self.assertEqual(await tasks.wait(token), {"state": "failed", "code": "producer_failed"})
        await tasks.aclose()

    async def test_cancelled_waiter_does_not_cancel_driver(self):
        tasks = BackgroundTasks()
        release = asyncio.Event()

        async def execute():
            await release.wait()

        token = tasks.start(execute())["token"]
        waiter = asyncio.create_task(tasks.wait(token))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertEqual(await tasks.wait(token, 0), {"state": "running"})
        release.set()
        self.assertEqual(await tasks.wait(token), {"state": "done"})
        await tasks.aclose()
