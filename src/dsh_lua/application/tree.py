"""应用持有的运行任务与来源事件；业务历史仍由Lua服务拥有。"""

import asyncio
from copy import deepcopy

from dsh_lua.api import ApplicationError


class TreeTasks:
    def __init__(self):
        self.jobs = {}
        self.events = {}
        self.previews = {}
        self.serials = {}
        self.changed = asyncio.Event()
        self.failures = {}

    def track(self, task, root):
        self.jobs[task] = root
        self.changed.set()

        def release(completed):
            self.jobs.pop(completed, None)
            if not completed.cancelled() and (error := completed.exception()) is not None:
                if getattr(error, "code", None) not in ("session_busy", "session_not_found", "invalid_turn_input"):
                    self.failures[root] = error
            self.changed.set()

        task.add_done_callback(release)

    def publish(self, root, frame):
        events = self.events.setdefault(root, [])
        previews = self.previews.setdefault(root, {})
        serial = self.serials.get(root, 0) + 1
        self.serials[root] = serial
        turn_id = frame["turn_id"]
        if frame["kind"] == "preview":
            previews[turn_id] = serial, deepcopy(frame)
        else:
            previews.pop(turn_id, None)
            events.append((serial, deepcopy(frame)))
        self.changed.set()

    def is_settled(self, root):
        return not any(owner == root for owner in self.jobs.values())

    async def wait(self, root):
        while True:
            self.changed.clear()
            jobs = [task for task, owner in self.jobs.items() if owner == root]
            if jobs:
                await asyncio.wait(jobs)
                continue
            await asyncio.sleep(0)
            if self.is_settled(root):
                if root in self.failures:
                    raise ApplicationError("tree_execution_failed") from self.failures[root]
                return {"state": "settled"}

    async def observe(self, root, after):
        if type(after) is not int or after < 0:
            raise ApplicationError("invalid_event_cursor")
        while True:
            self.changed.clear()
            cursor = self.serials.get(root, 0)
            if after > cursor:
                raise ApplicationError("invalid_event_cursor")
            events = [entry for entry in self.events.get(root, []) if entry[0] > after]
            events.extend(entry for entry in self.previews.get(root, {}).values() if entry[0] > after)
            if cursor > after or self.is_settled(root):
                events.sort(key=lambda entry: entry[0])
                return {"events": deepcopy([frame for _, frame in events]), "cursor": cursor,
                        "is_settled": self.is_settled(root)}
            await self.changed.wait()
