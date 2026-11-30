"""安装版压缩取消、审批与模型供给的真实竞争边界。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

from dsh_lua import RunInput
from dsh_lua.application.turn import TurnDriver
from dsh_lua.host.project_store import ProjectStore


_spec = spec_from_file_location("compaction_cancel_helpers", Path(__file__).with_name("test_compaction.py"))
helpers = module_from_spec(_spec)
_spec.loader.exec_module(helpers)
bounded = helpers.bounded


@pytest.fixture
def project(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return tmp_path / "home", workspace


@pytest.mark.parametrize("phase", ["supply", "before_commit", "after_commit"])
@bounded
async def test_compaction_cancel_boundaries(project, monkeypatch, phase):
    entered, release = asyncio.Event(), asyncio.Event()
    scenario = helpers.RecoveryGateway()
    original_dispatch, original_handle = TurnDriver.dispatch, ProjectStore.handle
    drivers, leases = {}, []
    armed, waiting_driver = False, None

    async def dispatch(self, operation, payload):
        if operation == "frame":
            drivers[payload["session_id"]] = self
        if armed and phase == "before_commit" and operation == "clock":
            leases.append("clock")
            if len(leases) == 2:
                entered.set()
                await release.wait()
        return await original_dispatch(self, operation, payload)

    async def handle(self, operation, payload):
        result = await original_handle(self, operation, payload)
        if phase == "after_commit" and operation == "append" and any(
            event["kind"] == "compaction/replace" for event in payload.get("events", [])
        ):
            entered.set()
            await release.wait()
        return result

    monkeypatch.setattr(TurnDriver, "dispatch", dispatch)
    monkeypatch.setattr(ProjectStore, "handle", handle)

    async def respond(payload, writer, reader):
        nonlocal armed
        if helpers.is_auxiliary(payload) and phase == "before_commit":
            await helpers.sse(writer, helpers.completed(helpers.SUMMARY))
            armed = True
        elif not helpers.is_auxiliary(payload) and helpers.CURRENT in helpers.content_text(payload) and phase == "supply":
            driver = drivers[session]
            await driver.model_slots.acquire()
            leases.append(driver.model_slots)
            await scenario(payload, writer, reader)
        else:
            await scenario(payload, writer, reader)

    async with helpers.application(project, respond, max_parallel_model_calls=2) as (app, requests, _, closed):
        session = await helpers.seed(app)
        if phase == "supply":
            original_open = TurnDriver._open_model

            async def opened(self, payload):
                nonlocal waiting_driver
                if payload.get("purpose") == "compaction":
                    waiting_driver = self
                    await self.model_slots.acquire()
                    leases.append(self.model_slots)
                    entered.set()
                return await original_open(self, payload)

            monkeypatch.setattr(TurnDriver, "_open_model", opened)
        run = await app.start_turn(RunInput(helpers.CURRENT, session_id=session))
        try:
            await helpers.reached(entered)
            if phase == "supply":
                for _ in range(100):
                    if waiting_driver.acquiring is not None:
                        break
                    await asyncio.sleep(0)
                assert waiting_driver.acquiring is not None and not waiting_driver.acquiring.done()
            await app.cancel_turn(session, run.turn_id)
        finally:
            release.set()
            for lease in leases:
                if isinstance(lease, asyncio.Semaphore):
                    lease.release()
        result = await run.result()
        assert result["state"] == "cancelled" and result["code"] == "turn_cancelled"
        facts = await helpers.events(app, session)
        replacements = helpers.selected(facts, "compaction/replace")
        assert len(replacements) == (1 if phase == "after_commit" else 0)
        assert helpers.selected(facts, "compaction/end")[-1]["state"] == (
            "succeeded" if phase == "after_commit" else "cancelled"
        )
        assert scenario.retries == 0
        if phase == "supply":
            assert not [request for request in requests if request.get("purpose") == "compaction"]
        count = len(requests)
        _, next_result, _ = await helpers.turn(app, "取消后供给仍可使用")
        assert next_result["state"] == "succeeded" and len(requests) == count + 1
        assert len(closed) == len(requests)


@bounded
async def test_compaction_auxiliary_approval_denied(project):
    scenario = helpers.RecoveryGateway()
    source = """
local catalog = require('profiles.backend')
catalog.plugins['compaction-approval'] = { setup = function(ctx)
    local calls = 0
    ctx:provide('permission_policy', function(request)
        if request.operation ~= 'model' then return 'allow' end
        calls = calls + 1
        return calls >= 4 and 'requires_approval' or 'allow'
    end)
end }
return catalog
"""
    overlay = [{"op": "replace", "id": "permission-policy", "plugin": "compaction-approval"}]
    async with helpers.application(project, scenario, catalog_source=source, caller_overlay=overlay) as (app, requests, _, _):
        session = await helpers.seed(app)
        run = await app.start_turn(RunInput(helpers.CURRENT, session_id=session))
        frames = run.frames()
        request_id = None
        async for frame in frames:
            if frame["kind"] == "approval_requested":
                request_id = frame["request_id"]
                break
        assert request_id is not None
        assert await app.respond_approval(request_id, "deny")
        result = await run.result()
        await frames.aclose()
        assert result["state"] == "failed" and result["code"] == "context_window_exceeded"
        assert not [request for request in requests if request.get("purpose") == "compaction"]
        facts = await helpers.events(app, session)
        assert not helpers.selected(facts, "compaction/replace")
        assert helpers.selected(facts, "compaction/end")[-1]["code"] == "permission_denied"
        assert scenario.retries == 0
