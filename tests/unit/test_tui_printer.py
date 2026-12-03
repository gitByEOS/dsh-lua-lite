"""事实区间去重与打印边界，不模拟终端选区。"""

import asyncio
from contextlib import suppress

import pytest

from dsh_lua.channels.tui.printer import FactPrinter


def test_persistent_ranges_merge_without_losing_out_of_order_history():
    async def run():
        captured = []
        async def emit(text):
            captured.append(text.plain)
        printer = FactPrinter(emit)
        worker = asyncio.create_task(printer.run())
        try:
            for seq in (3, 1, 2, 3, 9, 7, 8, 7):
                printer.enqueue({"kind": "assistant", "session_id": "root", "seq": seq, "text": str(seq)}, "root")
            await printer.drain()
            assert captured == ["助手：3", "助手：1", "助手：2", "助手：9", "助手：7", "助手：8"]
            assert printer._ranges["root"] == [(1, 3), (7, 9)]
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    asyncio.run(run())


def test_print_failure_drains_queue_and_reports_error_without_hanging():
    async def run():
        async def fail(text):
            raise OSError("终端写入失败")
        printer = FactPrinter(fail)
        worker = asyncio.create_task(printer.run())
        try:
            for seq in range(1, 4):
                printer.enqueue({"kind": "assistant", "session_id": "root", "seq": seq, "text": "正文"}, "root")
            with pytest.raises(OSError, match="终端写入失败"):
                await asyncio.wait_for(printer.drain(), 1)
            assert not printer.records
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    asyncio.run(run())


def test_preview_and_private_content_never_enter_committed_queue():
    async def run():
        captured = []
        async def emit(text):
            captured.append(text.plain)
        printer = FactPrinter(emit)
        worker = asyncio.create_task(printer.run())
        try:
            printer.enqueue({"kind": "preview", "session_id": "root", "text": "尚未提交"}, "root")
            printer.enqueue({"kind": "model_output", "session_id": "root", "seq": 1, "_private": {"text": "隐藏原文"}}, "root")
            await printer.drain()
            assert captured == []
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    asyncio.run(run())
