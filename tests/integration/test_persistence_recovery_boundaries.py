"""独立QA已确认窗口的真实恢复回归。"""

import asyncio
import base64
from copy import deepcopy
from functools import wraps
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
import pytest
import sqlite3


_helper_spec = spec_from_file_location("persistence_recovery_helpers", Path(__file__).with_name("test_persistence.py"))
_helpers = module_from_spec(_helper_spec)
_helper_spec.loader.exec_module(_helpers)


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 25))
    return run


@bounded
async def test_successful_image_result_keeps_original_bytes_after_interrupted_exchange(tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "first.png").write_bytes(_helpers.PNG_A)
    (workspace / "other.png").write_bytes(_helpers.PNG_B)
    with _helpers.Process(tmp_path, "execute", home=str(home), workspace=str(workspace),
                          images=True, mode="after-result") as process:
        initial = process.receive("started")
        assert process.receive("barrier")["phase"] == "after-result"
        before = await _helpers.tree_events(home, initial["project_id"], initial["session_id"])
        process.kill()
    succeeded = [event for event in before if event["kind"] == "tool_result"
                 and event["name"] == "read_image" and event["result"]["state"] == "succeeded"]
    assert succeeded
    requests = []

    async def model(request):
        requests.append(deepcopy(request))
        yield "恢复后原图仍可用"

    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, model_transport=model)) as app:
        run = await app.start_turn(RunInput("只检查已成功的图像", session_id=initial["session_id"]))
        assert (await run.result())["state"] == "succeeded"
    messages = [message for message in requests[0]["messages"] if message["role"] == "tool"]
    for event in succeeded:
        message = next(message for message in messages if message["tool_call_id"] == event["call_id"])
        assert message["result"] == event["result"]
        assert message.get("images"), "已成功read_image的原图不能在恢复工具消息时丢失"
        for image in message["images"]:
            assert base64.b64decode(image["data"], validate=True) in (_helpers.PNG_A, _helpers.PNG_B)
    after = await _helpers.tree_events(home, initial["project_id"], initial["session_id"])
    assert [event for event in after if event["kind"] == "tool_result"
            and event["call_id"] in {item["call_id"] for item in succeeded}] == succeeded
    assert not any("data" in image for event in after for image in event.get("images", []))


@bounded
async def test_inbox_claim_failure_keeps_pending_input_and_stops_new_execution(tmp_path, monkeypatch):
    from dsh_lua.host.project_store import ProjectStore

    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "visible.txt").write_text("真实工具正文")
    model = _helpers.Model(children=("worker-a",), hold=True)
    insert = ProjectStore._insert_event
    injected = []
    armed = False

    def fail_claim(self, event):
        nonlocal armed
        result = insert(self, event)
        if armed and event["kind"] == "inbox_claimed":
            armed = False
            injected.append(event)
            raise sqlite3.OperationalError("认领写入后提交前失败")
        return result

    monkeypatch.setattr(ProjectStore, "_insert_event", fail_claim)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, model_transport=model)) as app:
        root = await app.start_turn(RunInput("失败认领保留待消息"))
        await _helpers.reached(model.entered["worker-a"])
        await root.result()
        project = (await app.invoke("project_info", {}))["project_id"]
        armed = True
        model.release.set()
        with pytest.raises(ApplicationError):
            await app.invoke("wait", {"session_id": root.session_id})
        facts = await _helpers.tree_events(home, project, root.session_id)
        pending = _helpers.completion_facts(facts, "inbox_pending")
        assert injected and len(pending) == 1
        assert not _helpers.completion_facts(facts, "inbox_claimed")
        live = await app.invoke("agent_history", {"session_id": root.session_id})
        assert len(live["inbox"]) == 1 and live["inbox"][0]["source"]["run_id"] == pending[0]["source"]["run_id"]
        count = len(model.requests)
        with pytest.raises(ApplicationError) as error:
            await app.start_turn(RunInput("停止后不能继续模型", session_id=root.session_id))
        assert error.value.code.startswith("storage")
        assert len(model.requests) == count
    later = []

    async def model_after_restart(request):
        later.append(deepcopy(request))
        yield "重开后认领待消息"

    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                               model_transport=model_after_restart)) as app:
        run = await app.start_turn(RunInput("用户显式恢复", session_id=root.session_id))
        assert (await run.result())["state"] == "succeeded"
    sources = [message["source"] for message in later[0]["messages"]
               if message.get("source", {}).get("kind") == "subagent"]
    assert len(sources) == 1 and sources[0]["run_id"] == pending[0]["source"]["run_id"]
