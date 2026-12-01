"""安装版目标锁与自然清理竞争，不以存储写入充当锁信号。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

from dsh_lua import ApplicationSpec, open_application
from dsh_lua.host.project_store import ProjectStore


_spec = spec_from_file_location("continuable_concurrency_helpers", Path(__file__).with_name("test_continuable_subagents.py"))
helpers = module_from_spec(_spec)
_spec.loader.exec_module(helpers)
project = helpers.project
installed_wheel = helpers.installed_wheel
bounded = helpers.bounded


@pytest.mark.parametrize("boundary", ["admission_release", "activation_closing"])
@bounded
async def test_continuable_target_waits_for_explicit_signal(project, monkeypatch, boundary):
    home, workspace = project
    blocked, release, child_release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = ProjectStore.handle
    armed = False
    entered = False

    async def handle(self, operation, payload):
        nonlocal entered
        result = await original(self, operation, payload)
        candidates = payload.get("events", [])
        is_message = any(event["kind"] == "inbox_pending" and event.get("source", {}).get("kind") == "agent-message"
                         for event in candidates)
        is_finished = any(event["kind"] == "activation_finished" for event in candidates)
        if armed and not entered and operation == "append" and (
            (boundary == "admission_release" and is_message) or
            (boundary == "activation_closing" and is_finished)
        ):
            entered = True
            blocked.set()
            await release.wait()
        return result

    original_batch = ProjectStore.append_batch

    async def append_batch(self, events):
        nonlocal entered
        result = await original_batch(self, events)
        if armed and not entered and boundary == "activation_closing" and any(
            event["kind"] == "activation_finished" for event in events
        ):
            entered = True
            blocked.set()
            await release.wait()
        return result

    monkeypatch.setattr(ProjectStore, "handle", handle)
    monkeypatch.setattr(ProjectStore, "append_batch", append_batch)

    async def child(request, count, name):
        if count == 1:
            await child_release.wait()
        return "目标安全处理后续消息"

    script = helpers.Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, model_transport=script)) as app:
        root = await helpers.start(app)
        await helpers.reached(script.entered["worker"])
        relation = await helpers.relation(app, root)
        tasks = []
        try:
            armed = True
            if boundary == "admission_release":
                tasks.append(asyncio.create_task(helpers.send(app, root, message="锁释放前已确认的第一条")))
                await helpers.reached(blocked)
                tasks.append(asyncio.create_task(helpers.send(app, root, message="等待同目标准入的第二条")))
            else:
                child_release.set()
                await helpers.reached(blocked)
                tasks.append(asyncio.create_task(helpers.send(app, root, message="自然清理期间送达的新消息")))
            for _ in range(10):
                await asyncio.sleep(0)
            assert not tasks[-1].done(), "必须等待真实准入／清理，而不是直接报busy"
            release.set()
            ids = await asyncio.wait_for(asyncio.gather(*tasks), 5)
            assert len(set(ids)) == len(ids)
            child_release.set()
            await helpers.wait_tree(app, root.session_id)
            facts = await helpers.facts(app, relation["child_session_id"])
            messages = [event for event in facts if event["kind"] == "inbox_pending"
                        and event.get("source", {}).get("message_id") in ids]
            assert len(messages) == len(ids)
            requests = script.children["worker"]
            assert all(message["text"] in helpers.text(requests[-1]) for message in messages)
            created = helpers.selected(facts, "activation_created")
            assert len(created) == (1 if boundary == "admission_release" else 2)
            assert len(helpers.selected(facts, "activation_finished")) == len(created)
        finally:
            release.set()
            child_release.set()
            await asyncio.gather(*tasks, return_exceptions=True)
