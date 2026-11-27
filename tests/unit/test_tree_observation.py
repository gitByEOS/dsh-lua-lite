"""树观察合并临时预览，不重复保留累积正文。"""

import asyncio

from dsh_lua.application.tree import TreeTasks


def test_tree_observation_coalesces_preview_and_preserves_facts():
    async def run():
        tree = TreeTasks()
        identity = {"session_id": "root", "turn_id": "turn"}
        tree.publish("root", {**identity, "kind": "accepted"})
        tree.publish("root", {**identity, "kind": "preview", "text": "首"})
        first = await tree.observe("root", 0)
        assert [frame["kind"] for frame in first["events"]] == ["accepted", "preview"]
        for index in range(100):
            tree.publish("root", {**identity, "kind": "preview", "text": str(index)})
        assert len(tree.events["root"]) == 1 and len(tree.previews["root"]) == 1
        second = await tree.observe("root", first["cursor"])
        assert second["events"] == [{**identity, "kind": "preview", "text": "99"}]
        tree.publish("root", {**identity, "kind": "assistant", "text": "99"})
        tree.publish("root", {**identity, "kind": "terminal", "state": "succeeded"})
        final = await tree.observe("root", second["cursor"])
        assert [frame["kind"] for frame in final["events"]] == ["assistant", "terminal"]
        assert not tree.previews["root"]
        late = await tree.observe("root", 0)
        assert [frame["kind"] for frame in late["events"]] == ["accepted", "assistant", "terminal"]

    asyncio.run(run())
