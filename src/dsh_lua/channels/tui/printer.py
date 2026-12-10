"""按持久身份只追加一次的公开事实打印队列。"""

import asyncio
from collections import defaultdict, deque

from dsh_lua.channels.tui.screen import transcript_text
from dsh_lua.channels.tui.state import committed_text


class FactPrinter:
    def __init__(self, print_above, width=None):
        self._print_above = print_above
        self._width = width or (lambda: 80)
        self._ranges = defaultdict(list)
        self._pending = asyncio.Queue()
        self.records = deque(maxlen=500)
        self.issue = None

    def enqueue(self, event, selected_session):
        session, seq = event.get("session_id"), event.get("seq")
        if not isinstance(session, str) or type(seq) is not int:
            return
        if not self._claim(session, seq):
            return
        text = committed_text(event, selected_session)
        if text:
            self._pending.put_nowait(text)

    def _claim(self, session, seq):
        ranges = self._ranges[session]
        if any(start <= seq <= end for start, end in ranges):
            return False
        ranges.append((seq, seq))
        merged = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        self._ranges[session] = merged
        return True

    async def run(self):
        while True:
            text = await self._pending.get()
            try:
                if self.issue is None:
                    await self._print_above(transcript_text(text, self._width()))
                    self.records.append(text)
            except Exception as error:
                self.issue = error
            finally:
                self._pending.task_done()

    async def drain(self):
        await self._pending.join()
        if self.issue is not None:
            raise self.issue
