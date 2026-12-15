"""向真实管道写出版本化帧，写满时有界等待。"""

import asyncio
import json
import os
from contextlib import contextmanager


class OutputError(Exception):
    pass


@contextmanager
def output_mode(fd):
    was_blocking = os.get_blocking(fd)
    os.set_blocking(fd, False)
    try:
        yield
    finally:
        os.set_blocking(fd, was_blocking)


async def _wait_writable(fd):
    loop = asyncio.get_running_loop()
    ready = loop.create_future()

    def notify():
        if not ready.done():
            ready.set_result(None)

    loop.add_writer(fd, notify)
    try:
        await ready
    finally:
        loop.remove_writer(fd)


class Output:
    def __init__(self, format, timeout, fd=1):
        self.format, self.timeout, self.fd = format, timeout, fd
        self._text = ""
        self._thinking = ""
        self._thinking_open = False
        self._turn_id = None

    async def _write(self, text):
        data = memoryview(text.encode("utf-8"))
        try:
            async with asyncio.timeout(self.timeout):
                while data:
                    try:
                        data = data[os.write(self.fd, data):]
                    except BlockingIOError:
                        await _wait_writable(self.fd)
        except TimeoutError:
            raise OutputError("输出超时，下游未及时读取") from None
        except OSError:
            raise OutputError("无法写入标准输出") from None

    async def _json(self, frame):
        await self._write(json.dumps({"version": 1, **frame}, ensure_ascii=False, separators=(",", ":")) + "\n")

    async def _thinking_text(self, text):
        suffix = text[len(self._thinking):] if text.startswith(self._thinking) else "\n" + text
        if suffix:
            await self._write(suffix)
        self._thinking = text
        self._thinking_open = True

    async def frame(self, frame):
        kind = frame["kind"]
        if kind == "preview" and frame.get("channel") == "thinking":
            if self.format == "jsonl":
                await self._json(frame)
            else:
                await self._thinking_text(frame["text"])
            return
        if self.format == "jsonl":
            if kind in ("accepted", "turn_accepted", "preview"):
                await self._json(frame)
            else:
                await self._json({"kind": "event", "event": frame})
            return
        if kind in ("preview", "assistant"):
            if self._thinking_open:
                await self._write("\n")
                self._thinking_open = False
            if frame.get("turn_id") != self._turn_id:
                if self._text:
                    await self._write("\n")
                self._turn_id, self._text = frame.get("turn_id"), ""
            text = frame["text"]
            suffix = text[len(self._text):] if text.startswith(self._text) else "\n[正文已更新]\n" + text
            await self._write(suffix)
            self._text = text

    async def result(self, result):
        if self.format == "jsonl":
            await self._json({"kind": "result", **result})
        elif self._text:
            await self._write("\n")
