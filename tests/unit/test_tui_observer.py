"""连续续聊撞上旧观察器结束时，新轮仍必须继续观察。"""

import asyncio

from dsh_lua import ApplicationSpec
from dsh_lua.channels.tui.controller import TuiController


def test_new_turn_admitted_during_settlement_keeps_observer_alive():
    async def run():
        controller = TuiController(ApplicationSpec())
        controller.state.select("root")
        controller._observer_revisions["root"] = 1
        observed = []
        class Backend:
            async def invoke(self, operation, payload):
                if operation == "observe":
                    observed.append(payload["after_event_id"])
                    if len(observed) == 1:
                        return {"cursor": 1, "events": [], "is_settled": True}
                    return {"cursor": 2, "events": [{"kind": "terminal", "seq": 2, "event_id": 2,
                            "session_id": "root", "turn_id": "new", "state": "succeeded"}], "is_settled": True}
                if operation == "wait":
                    return {"state": "succeeded"}
                raise AssertionError(operation)
        controller.app = Backend()
        async def refresh(root):
            if len(observed) == 1:
                controller._observer_revisions["root"] += 1
                controller.state.current_turns["root"] = "new"
                controller.state.turn_state = "running"
        controller.refresh_work = refresh
        await controller._watch("root")
        assert observed == [0, 1]
        assert controller.state.turn_state == "succeeded"
        assert not controller.state.current_turns
    asyncio.run(run())
