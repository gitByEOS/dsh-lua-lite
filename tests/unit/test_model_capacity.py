"""模型供给等待是可取消I/O，许可不跨流关闭。"""

import asyncio

from dsh_lua.application.turn import TurnDriver
from dsh_lua.host.image_input import ImageBudget


def test_cancel_waiting_model_slot_does_not_dispatch_or_leak():
    async def run():
        calls = []

        async def transport(payload):
            calls.append(payload)
            yield "不应调用"

        slots = asyncio.Semaphore(1)
        await slots.acquire()
        driver = TurnDriver(transport, None, ImageBudget(()), model_slots=slots)
        task = asyncio.create_task(driver.dispatch("model_open", {}))
        await asyncio.sleep(0)
        driver.wake(True)
        outcome, = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(outcome, asyncio.CancelledError)
        assert not calls
        slots.release()
        await asyncio.wait_for(slots.acquire(), 1)
        assert slots.locked()
        slots.release()
        await driver.dispatch("model_close", None)

    asyncio.run(asyncio.wait_for(run(), 3))


def test_model_initialization_failure_returns_slot_once():
    async def run():
        slots = asyncio.Semaphore(1)

        def transport(payload):
            raise RuntimeError("预期初始化失败")

        driver = TurnDriver(transport, None, ImageBudget(()), model_slots=slots)
        try:
            await driver.dispatch("model_open", {})
        except RuntimeError:
            pass
        else:
            raise AssertionError("必须报告初始化失败")
        await driver.dispatch("model_close", None)
        await driver.dispatch("model_close", None)
        await asyncio.wait_for(slots.acquire(), 1)
        assert slots.locked()
        slots.release()

    asyncio.run(asyncio.wait_for(run(), 3))
