"""安装版Jobs验收：登记、准入、通知、持久化及关闭。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import json
import os
import signal
import sys
from contextlib import asynccontextmanager

import pytest
from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application

_SPEC = spec_from_file_location("jobs_support", Path(__file__).with_name("test_jobs_support.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed_wheel, project, bounded = support.installed_wheel, support.project, support.bounded


@bounded
async def test_ac_jb_001(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        info = await app.invoke("project_info", {})
        async def check_durable_before_execution(label):
            home, _ = project
            async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
                sessions = await reader.invoke("list_sessions", {"project_id": info["project_id"]})
                stored = [await support.events(reader, item["session_id"], info["project_id"]) for item in sessions["sessions"]]
            assert any(event.get("label") == label and event["kind"] == "job/registered"
                       for facts in stored for event in facts), "done入口前登记必须可被独立读者观察"
        producer.before_enter = check_durable_before_execution
        try:
            handle, job_id = await support.start_job(app, model, "登记先于执行")
            await support.reached(producer.entered["登记先于执行"])
            assert re.fullmatch(r"task-[0-9a-f]{16}", job_id)
            facts = await support.events(app, handle.session_id)
            registered = support.selected(facts, "job/registered")
            assert len(registered) == 1 and registered[0]["job_id"] == job_id
            assert not support.selected(facts, "job/settled")
            assert producer.calls["登记先于执行"] == 1
            assert not producer.release["登记先于执行"].is_set()
            receipt = support.selected(facts, "tool_result")
            assert receipt[0]["result"] == {"state": "succeeded", "value": {"job_id": job_id}}
            assert (await handle.result())["state"] == "succeeded"
        finally:
            producer.release_all()


@pytest.mark.parametrize("behavior,code", (("construct_fail", "probe_constructor_failed"),
    ("construct_yield", "job_constructor_yielded")))
@bounded
async def test_ac_jb_002(project, behavior, code):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, returned = await model.run(app, support.call("jobs_probe", {
                "label": "坏构造", "behavior": behavior}))
            assert returned["jobs_probe"] == {"state": "failed", "code": code}
            assert not producer.calls and not support.selected(await support.events(app, owner.session_id), "job/registered")
            for index in range(10):
                await support.start_job(app, model, str(index), session_id=owner.session_id)
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_021(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        owner, returned = await model.run(app, support.call("jobs_probe", {
            "label": "伪造owner", "invalid_owner": True}))
        assert returned["jobs_probe"] == {"state": "failed", "code": "job_owner_not_live"}
        assert not producer.calls and not support.selected(await support.events(app, owner.session_id), "job/registered")


@bounded
async def test_ac_jb_020(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model, caller_overlay=[{
            "op": "remove", "id": "tool-jobs"}])) as app:
        owner, returned = await model.run(app, support.call("jobs_probe", {"label": "无控制器"}))
        assert returned["jobs_probe"] == {"state": "failed", "code": "job_controller_unavailable"}
        assert not producer.calls and not support.selected(await support.events(app, owner.session_id), "job/registered")


@bounded
async def test_ac_jb_022(project):
    producer, model = support.Producer(), support.ToolDialogue()
    source = support.PROBE_CATALOG.replace("return catalog", r'''
catalog.plugins["one-shot-provider"] = { inject = { subagent = true }, setup = function(ctx)
    ctx.subagent:register_provider(ctx, "spawn", { start = function(request)
        return host.await("turn.child_start", request)
    end })
end }
return catalog''')
    captured = []
    async def child_model(request):
        is_child = any(item.get("source", {}).get("kind") == "agent-message"
                       or item.get("text") == "明确一次性" for item in request["messages"])
        if not support.results(request):
            yield support.batch(support.call("jobs_probe", {"label": "一次性子不可起任务"}) if is_child else
                support.call("subagent", {"name": "one-shot", "description": "一次性任务", "prompt": "明确一次性"}))
        else:
            captured.extend(support.results(request) if is_child else [])
            yield "一次性拒绝已核验"
    spec = producer.spec(project, child_model, caller_overlay=[{"op": "replace",
        "id": "subagent-spawn-in-process", "plugin": "one-shot-provider"}])
    from dataclasses import replace
    async with open_application(replace(spec, catalog_source=source)) as app:
        root = await app.start_turn(RunInput("一次性owner前置拒绝"))
        await app.invoke("wait", {"session_id": root.session_id})
        assert captured[-1]["result"] == {"state": "failed", "code": "job_owner_not_resumable"}
        assert not producer.calls


@bounded
async def test_ac_jb_003(project, monkeypatch):
    from dsh_lua.host.project_store import ProjectStore

    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            first, job_id = await support.start_job(app, model, "占额0")
            for index in range(1, 9):
                await support.start_job(app, model, "占额" + str(index), session_id=first.session_id)
            original = ProjectStore._append_batch
            import threading
            registering, register_release = asyncio.Event(), threading.Event()
            loop = asyncio.get_running_loop()
            def hold_registration(store, headers, rows):
                if any(row["kind"] == "job/registered" and row.get("label") == "竞争甲" for row in rows):
                    loop.call_soon_threadsafe(registering.set)
                    assert register_release.wait(8), "注册屏障未放行"
                return original(store, headers, rows)
            monkeypatch.setattr(ProjectStore, "_append_batch", hold_registration)
            racing = asyncio.create_task(model.run(app,
                support.call("jobs_probe", {"label": "竞争甲"}, "race-a"),
                support.call("jobs_probe", {"label": "竞争乙"}, "race-b"), session_id=first.session_id))
            try:
                await support.reached(registering)
                assert producer.calls["竞争甲"] == producer.calls["竞争乙"] == 0
                register_release.set()
                _, returned = await racing
            finally:
                register_release.set()
                await asyncio.gather(racing, return_exceptions=True)
            states = sorted(item["state"] for item in returned.values())
            assert states == ["failed", "succeeded"]
            assert next(item for item in returned.values() if item["state"] == "failed")["code"] == "job_limit_reached"
            listing = await support.job_operation(app, "job_list", first.session_id)
            assert len(listing["jobs"]) == 10
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_023(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            first, job_id = await support.start_job(app, model, "占额0")
            for index in range(1, 10):
                await support.start_job(app, model, "占额" + str(index), session_id=first.session_id)
            producer.hold_cancel.add("占额0")
            stopping = asyncio.create_task(support.job_operation(app, "job_kill", first.session_id, job_id=job_id))
            try:
                await support.reached(producer.cancel_entered["占额0"])
                _, denied = await model.run(app, support.call("jobs_probe", {"label": "收尾仍占额"}),
                                             session_id=first.session_id)
                assert denied["jobs_probe"] == {"state": "failed", "code": "job_limit_reached"}
            finally:
                producer.cancel_release["占额0"].set()
                await stopping
            await support.job_operation(app, "job_output", first.session_id, job_id=job_id, wait_ms=8000)
            await app.invoke("wait", {"session_id": first.session_id})
            await support.start_job(app, model, "已释放可再入", session_id=first.session_id)
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_044(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            first, _ = await support.start_job(app, model, "首主0")
            for index in range(1, 10):
                await support.start_job(app, model, "首主" + str(index), session_id=first.session_id)
            _, denied = await model.run(app, support.call("jobs_probe", {"label": "首主超额"}), session_id=first.session_id)
            assert denied["jobs_probe"] == {"state": "failed", "code": "job_limit_reached"}
            other, _ = await support.start_job(app, model, "另一个owner")
            assert other.session_id != first.session_id
            assert len((await support.job_operation(app, "job_list", first.session_id))["jobs"]) == 10
            assert len((await support.job_operation(app, "job_list", other.session_id))["jobs"]) == 1
        finally:
            producer.release_all()


@pytest.mark.parametrize("phase", ("before_register", "after_register"))
@bounded
async def test_ac_jb_004(project, monkeypatch, phase):
    await storage_failure_case(project, monkeypatch, phase)


@pytest.mark.parametrize("phase", ("before_settle", "after_settle"))
@bounded
async def test_ac_jb_024(project, monkeypatch, phase):
    await storage_failure_case(project, monkeypatch, phase)


async def storage_failure_case(project, monkeypatch, phase):
    from dsh_lua.host.project_store import ProjectStore

    actual = ProjectStore._append_batch
    import threading
    injected = threading.Event()
    expected = "job/registered" if "register" in phase else "job/settled"

    def failing(self, headers, rows):
        kinds = [row["kind"] for row in rows]
        if expected not in kinds or injected.is_set():
            return actual(self, headers, rows)
        injected.set()
        if "settle" in phase:
            assert "inbox_pending" in kinds, "结算和通知必须同一提交批次"
        if phase.startswith("after"):
            actual(self, headers, rows)
            raise ApplicationError("storage_result_unknown")
        raise ApplicationError("storage_error")

    monkeypatch.setattr(ProjectStore, "_append_batch", failing)
    producer, model = support.Producer(), support.ToolDialogue()
    app = None
    owner = None
    project_id = None
    try:
        async with open_application(producer.spec(project, model)) as app:
            project_id = (await app.invoke("project_info", {}))["project_id"]
            if "register" in phase:
                key = "注册故障"
                model.commands[key] = support.batch(support.call("jobs_probe", {"label": key}))
                owner = await app.start_turn(RunInput(key))
                outcome = await owner.result()
                assert outcome["state"] != "succeeded", outcome
            else:
                owner, _ = await support.start_job(app, model, "结算故障")
                await support.reached(producer.entered["结算故障"])
                producer.release["结算故障"].set()
            assert await asyncio.to_thread(injected.wait, 8)
    except ApplicationError as issue:
        assert issue.code.startswith("storage_") or issue.code == "job_cleanup_failed", issue.code
    finally:
        producer.release_all()
    assert injected.is_set() and owner is not None
    assert sum(producer.calls.values()) == (0 if "register" in phase else 1)
    home, _ = project
    async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
        facts = await support.events(reader, owner.session_id, project_id)
    settled = support.selected(facts, "job/settled")
    pending = [entry for entry in support.selected(facts, "inbox_pending") if entry.get("source", {}).get("kind") == "job"]
    assert len(settled) == len(pending)
    assert len(support.selected(facts, "job/registered")) == (0 if phase == "before_register" else 1)
    assert len(settled) == (1 if phase == "after_settle" else 0)


@bounded
async def test_ac_jb_005(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            first, job_id = await support.start_job(app, model, "本主输出", chunks=[{"channel": "stdout", "text": "仅本主可读"}])
            other, _ = await model.run(app, support.call("read_file", {"name": "visible.txt"}))
            await support.reached(producer.entered["本主输出"])
            before = await support.job_operation(app, "job_observe", first.session_id, job_id=job_id)
            for operation, extra in (("job_output", {}), ("job_output", {"wait_ms": 300000}),
                                     ("job_observe", {}), ("job_kill", {})):
                with pytest.raises(ApplicationError) as issue:
                    await support.job_operation(app, operation, other.session_id, job_id=job_id, **extra)
                assert issue.value.code == "job_foreign_session"
            assert not producer.cancelled
            assert await support.job_operation(app, "job_observe", first.session_id, job_id=job_id) == before
            own = await support.job_operation(app, "job_output", first.session_id, job_id=job_id)
            assert own["stdout"]["text"] == "仅本主可读"
            with pytest.raises(ApplicationError, match="job_not_found"):
                await support.job_operation(app, "job_output", first.session_id, job_id="task-0000000000000000")
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_006(project):
    producer, model = support.Producer(), support.ToolDialogue()
    chunks = [{"channel": "stdout", "text": "中文😀" * 30000},
              {"channel": "stderr", "text": "错误𠮷" * 13000},
              {"channel": "log", "text": "观察私密日志" * 1000},
              {"channel": "stdout", "text": "可见末尾😀"}]
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, job_id = await support.start_job(app, model, "UTF8环", chunks=chunks)
            await support.reached(producer.entered["UTF8环"])
            observed = await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id)
            assert sum(len(observed[key]["text"].encode()) for key in ("stdout", "stderr", "log")) <= 256 * 1024
            assert observed["is_truncated"] and observed["stdout"]["from_offset"] > 0
            assert observed["stdout"]["text"].endswith("可见末尾😀")
            assert observed["stdout"]["next_offset"] == len((chunks[0]["text"] + chunks[3]["text"]).encode())
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_036(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, job_id = await support.start_job(app, model, "读取游标", chunks=[
                {"channel": "stdout", "text": "只消费一次😀"}, {"channel": "log", "text": "私有日志"}])
            await support.reached(producer.entered["读取游标"])
            observed = await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id)
            read = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id)
            assert read["stdout"] == observed["stdout"] and "log" not in read
            assert await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id) == observed
            empty = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id)
            assert empty["stdout"]["text"] == empty["stderr"]["text"] == ""
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_037(project):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, job_id = await support.start_job(app, model, "UTF8环", chunks=[
                {"channel": "stdout", "text": "中文😀" * 30000},
                {"channel": "stderr", "text": "错误𠮷" * 13000},
                {"channel": "log", "text": "观察私密日志" * 1000}])
            await support.reached(producer.entered["UTF8环"])
            producer.release["UTF8环"].set()
            terminal = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id, wait_ms=8000)
            assert terminal["status"] == "completed"
            retained = await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id)
            assert sum(len(retained[key]["text"].encode()) for key in ("stdout", "stderr", "log")) <= 16 * 1024
            assert retained["result"] == {"label": "UTF8环", "completed": True}
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_007(project, monkeypatch):
    await output_wait_case(project, monkeypatch, "timeout")


@bounded
async def test_ac_jb_038(project, monkeypatch):
    await output_wait_case(project, monkeypatch, "cancel")


@bounded
async def test_ac_jb_039(project, monkeypatch):
    await output_wait_case(project, monkeypatch, "message")


@bounded
async def test_ac_jb_040(project, monkeypatch):
    await output_wait_case(project, monkeypatch, "result")


async def output_wait_case(project, monkeypatch, action):
    from dsh_lua.application import Application

    original_wait = Application._resource_signal
    wait_entered = asyncio.Event()
    async def observe_wait(self, operation, payload):
        if operation == "job_wait":
            wait_entered.set()
        return await original_wait(self, operation, payload)
    monkeypatch.setattr(Application, "_resource_signal", observe_wait)
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, job_id = await support.start_job(app, model, "等待不取消", chunks=[{"channel": "stdout", "text": "只能消费一次"}])
            await support.reached(producer.entered["等待不取消"])
            if action == "timeout":
                timed = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id, wait_ms=25)
                assert timed["status"] == "running" and "result" not in timed
                assert not producer.cancelled
                return
            if action == "cancel":
                waiting = asyncio.create_task(support.job_operation(app, "job_output", owner.session_id,
                                                                   job_id=job_id, wait_ms=300000))
                await support.reached(wait_entered)
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)
                assert not producer.cancelled
                producer.release["等待不取消"].set()
                final = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id, wait_ms=8000)
                assert final["result"] == {"label": "等待不取消", "completed": True}
                return
            if action == "message":
                steered = asyncio.create_task(support.job_operation(app, "job_output", owner.session_id,
                                                                   job_id=job_id, wait_ms=300000))
                await support.reached(wait_entered)
                assert not steered.done(), "原始启动input不能提前打断等待"
                new_input = await app.start_turn(RunInput("等待开始后新增用户消息", session_id=owner.session_id))
                early = await asyncio.wait_for(steered, 8)
                assert early["status"] == "running" and "result" not in early
                await new_input.result()
                assert not producer.cancelled
                producer.release["等待不取消"].set()
                final = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id, wait_ms=8000)
                assert final["result"] == {"label": "等待不取消", "completed": True}
                return
            producer.release["等待不取消"].set()
            reads = await asyncio.gather(*(support.job_operation(app, "job_output", owner.session_id,
                job_id=job_id, wait_ms=8000) for _ in range(2)))
            assert all(item["status"] == "completed" for item in reads)
            assert len([item for item in reads if "result" in item]) == 1
            retained = await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id)
            assert retained["result"] == {"label": "等待不取消", "completed": True}
            assert sum(producer.calls.values()) == 1
        finally:
            producer.release_all()


@pytest.mark.parametrize("behavior", ("instant", "failed", "kill"))
@bounded
async def test_ac_jb_008(project, behavior):
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        try:
            owner, job_id = await support.start_job(app, model, behavior,
                behavior="instant" if behavior == "instant" else "failed" if behavior == "failed" else "normal")
            if behavior == "kill":
                await support.reached(producer.entered[behavior])
                await support.job_operation(app, "job_kill", owner.session_id, job_id=job_id)
                producer.release[behavior].set()
            terminal = await support.job_operation(app, "job_output", owner.session_id, job_id=job_id, wait_ms=8000)
            await app.invoke("wait", {"session_id": owner.session_id})
            assert terminal["status"] == {"instant": "completed", "failed": "failed", "kill": "killed"}[behavior]
            before = await support.events(app, owner.session_id)
            await support.job_operation(app, "job_kill", owner.session_id, job_id=job_id)
            after = await support.events(app, owner.session_id)
            settled = support.selected(after, "job/settled")
            assert len(settled) == 1 and settled[0]["producer_reported"] is True
            notifications = [event for event in support.selected(after, "inbox_pending")
                             if event.get("source", {}).get("job_id") == job_id]
            assert len(notifications) == 1 and notifications[0]["source"]["message_id"] == "job:" + job_id
            assert support.selected(before, "tool_result") == support.selected(after, "tool_result")
        finally:
            producer.release_all()


@bounded
async def test_ac_jb_025(project, monkeypatch):
    from dsh_lua.host.project_store import ProjectStore
    import threading

    producer = support.Producer()
    child_id = None

    async def model(request):
        nonlocal child_id
        is_child = any(item.get("source", {}).get("kind") == "agent-message"
                       and "释放竞态子任务" in item.get("text", "") for item in request["messages"])
        if is_child:
            child_id = request["session_id"]
            if not support.results(request):
                yield support.batch(support.call("jobs_probe", {"label": "释放竞态"}))
            else:
                yield "子本轮完成"
        elif not support.results(request):
            yield support.batch(support.call("subagent", {"name": "dispose-race",
                "description": "释放通知准入", "prompt": "释放竞态子任务"}))
        else:
            yield "父已处理"

    async with open_application(producer.spec(project, model)) as app:
        root = await app.start_turn(RunInput("准备子释放竞态"))
        await app.invoke("wait", {"session_id": root.session_id})
        entered, release = asyncio.Event(), threading.Event()
        actual, loop = ProjectStore._append_batch, asyncio.get_running_loop()
        disposing_entered = asyncio.Event()
        dispatch = app._control_host

        async def observe_dispose(operation, payload):
            if operation == "agent_wait" and payload.get("session_id") == child_id:
                disposing_entered.set()
            return await dispatch(operation, payload)

        monkeypatch.setattr(app, "_control_host", observe_dispose)

        def hold(store, headers, rows):
            if any(row["kind"] == "activation_created" and row["session_id"] == child_id for row in rows):
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(8), "通知准入屏障未放行"
            return actual(store, headers, rows)

        monkeypatch.setattr(ProjectStore, "_append_batch", hold)
        disposing = None
        try:
            producer.release["释放竞态"].set()
            await support.reached(entered)
            disposing = asyncio.create_task(app.invoke("dispose_session", {"session_id": child_id}))
            await support.reached(disposing_entered)
            assert not disposing.done(), "释放必须等待已在途的通知准入收口"
            release.set()
            assert await asyncio.wait_for(disposing, 8)
            await asyncio.wait_for(app.invoke("wait", {"session_id": root.session_id}), 8)
            facts = await support.events(app, child_id)
            assert len(support.selected(facts, "activation_created")) == len(support.selected(facts, "activation_finished"))
            agents = await app.invoke("list_agents", {"session_id": root.session_id})
            target = next(agent for agent in agents["agents"] if agent["session_id"] == child_id)
            assert target["state"] != "scheduled"
        finally:
            release.set()
            producer.release_all()
            if disposing is not None:
                await asyncio.gather(disposing, return_exceptions=True)


@pytest.mark.parametrize("state", ("busy", "idle", "settled_child"))
@bounded
async def test_ac_jb_009(project, state):
    producer, dialogue = support.Producer(), support.ToolDialogue()
    blocked, release = asyncio.Event(), asyncio.Event()
    requests = []
    child_id = None

    async def model(request):
        nonlocal child_id
        requests.append(request)
        is_child = any(item.get("source", {}).get("kind") == "agent-message"
                       and "子后台任务" in item.get("text", "") for item in request["messages"])
        if state == "settled_child" and is_child:
            child_id = request["session_id"]
            if not support.results(request):
                yield support.batch(support.call("jobs_probe", {"label": "子完成后通知"}))
            else:
                yield "子首个activation已结束"
            return
        if state == "settled_child" and not support.results(request):
            yield support.batch(support.call("subagent", {"name": "job-child", "description": "后台通知",
                                                          "prompt": "子后台任务"}))
            return
        if state != "settled_child":
            async for item in dialogue(request):
                if state == "busy" and support.results(request):
                    blocked.set()
                    await release.wait()
                yield item
            return
        yield "父已处理通知"

    async with open_application(producer.spec(project, model)) as app:
        try:
            if state == "settled_child":
                root = await app.start_turn(RunInput("创建可继续子任务"))
                await app.invoke("wait", {"session_id": root.session_id})
                assert child_id is not None
                before = await support.events(app, child_id)
                assert len(support.selected(before, "activation_finished")) == 1
                listing = await support.job_operation(app, "job_list", child_id)
                job_id = listing["jobs"][0]["job_id"]
                owner, label = child_id, "子完成后通知"
            else:
                prompt = "任务通知场景"
                dialogue.commands[prompt] = support.batch(support.call("jobs_probe", {"label": prompt}))
                root = await app.start_turn(RunInput(prompt))
                if state == "busy":
                    await support.reached(blocked)
                else:
                    await root.result()
                await support.reached(producer.entered[prompt])
                listing = await support.job_operation(app, "job_list", root.session_id)
                job_id = listing["jobs"][0]["job_id"]
                owner, label = root.session_id, prompt
            producer.release[label].set()
            await support.job_operation(app, "job_output", owner, job_id=job_id, wait_ms=8000)
            release.set()
            await app.invoke("wait", {"session_id": root.session_id})
            facts = await support.events(app, owner)
            pending = [entry for entry in support.selected(facts, "inbox_pending")
                       if entry.get("source", {}).get("job_id") == job_id]
            claimed = [entry for entry in support.selected(facts, "inbox")
                       if entry.get("source", {}).get("job_id") == job_id]
            assert len(pending) == len(claimed) == 1
            assert len([entry for entry in support.selected(facts, "job_completed")
                        if entry.get("source", {}).get("job_id") == job_id or entry.get("job_id") == job_id]) == 1
            assert not [entry for entry in support.selected(facts, "subagent_completed")
                        if entry.get("source", {}).get("job_id") == job_id]
            if state == "settled_child":
                activations = support.selected(facts, "activation_created")
                assert len(activations) == 2 and activations[0]["run_id"] != activations[1]["run_id"]
            elif state == "idle":
                assert len({request["turn_id"] for request in requests}) == 2
        finally:
            release.set()
            producer.release_all()


@bounded
async def test_ac_jb_010(project):
    await compaction_surface_case(project, "unread")


@bounded
async def test_ac_jb_041(project):
    await compaction_surface_case(project, "read")


@bounded
async def test_ac_jb_042(project):
    await compaction_surface_case(project, "locked")


async def compaction_surface_case(project, observation):
    from dsh_lua.host.model_http import ModelGatewayError

    producer, model = support.Producer(), support.ToolDialogue()
    unseen, read_marker, log = "未读独有标记-JB010", "主动读取片段-JB010", "不可泄漏日志-JB010"
    compacting, compact_release = asyncio.Event(), asyncio.Event()
    auxiliary, overflowed = [], []

    async def transport(request):
        if request.get("purpose") == "compaction":
            auxiliary.append(request)
            compacting.set()
            await compact_release.wait()
            yield "旧事实已汇总，保留当前目标和已读取任务片段"
            return
        latest = request["messages"][-1].get("text", "")
        if latest == "触发真实压缩" and not overflowed:
            overflowed.append(True)
            raise ModelGatewayError("context_window_exceeded")
        async for item in model(request):
            yield item

    async with open_application(producer.spec(project, transport, max_context=16384)) as app:
        try:
            owner, unread_id = await support.start_job(app, model, "未读任务", chunks=[
                {"channel": "stdout", "text": unseen}, {"channel": "log", "text": log}])
            _, read_id = await support.start_job(app, model, "已读任务", session_id=owner.session_id,
                chunks=[{"channel": "stdout", "text": read_marker}, {"channel": "log", "text": log}])
            await support.reached(producer.entered["未读任务"])
            await support.reached(producer.entered["已读任务"])
            _, returned = await model.run(app, support.call("job_output", {"job_id": read_id}),
                                          session_id=owner.session_id)
            output = support.successful(returned["job_output"])
            assert output["stdout"]["text"] == read_marker and "log" not in output
            await model.run(app, support.call("read_file", {"name": "visible.txt"}), session_id=owner.session_id)
            compact_turn = await app.start_turn(RunInput("触发真实压缩", session_id=owner.session_id))
            await support.reached(compacting)
            producer.release_all()
            await support.job_operation(app, "job_output", owner.session_id, job_id=unread_id, wait_ms=8000)
            during = await support.events(app, owner.session_id)
            if observation == "locked":
                assert support.selected(during, "job/settled")
                assert not support.selected(during, "compaction/replace")
            compact_release.set()
            assert (await compact_turn.result())["state"] == "succeeded"
            await app.invoke("wait", {"session_id": owner.session_id})
            facts = await support.events(app, owner.session_id)
            assert len(support.selected(facts, "compaction/replace")) == 1
            material = json.dumps(auxiliary, ensure_ascii=False)
            serial = json.dumps(facts, ensure_ascii=False)
            model_text = json.dumps(model.requests, ensure_ascii=False)
            if observation == "unread":
                assert unseen not in material and log not in material
                assert unseen not in serial and log not in serial
                assert unseen not in model_text and log not in model_text
            elif observation == "read":
                assert read_marker in material
                assert read_marker in serial
                assert read_marker in model_text
            else:
                assert len(support.selected(facts, "compaction/replace")) == 1
                pending = [event for event in support.selected(facts, "inbox_pending")
                           if event.get("source", {}).get("job_id") == unread_id]
                assert len(pending) == 1
        finally:
            compact_release.set()
            producer.release_all()


@bounded
async def test_ac_jb_011(project):
    await lifecycle_case(project, "interrupt")


@pytest.mark.parametrize("action", ("dispose_session", "drain", "aclose"))
@bounded
async def test_ac_jb_026(project, action):
    await lifecycle_case(project, action)


async def lifecycle_case(project, action):
    producer, model = support.Producer(), support.ToolDialogue()
    hold, release = asyncio.Event(), asyncio.Event()
    async def transport(request):
        if request["messages"][-1].get("text") == "挂住当前Agent":
            hold.set()
            await release.wait()
            yield "当前轮结束"
            return
        async for item in model(request):
            yield item
    async with open_application(producer.spec(project, transport)) as app:
        try:
            owner, job_id = await support.start_job(app, model, "所属范围")
            other, other_id = await support.start_job(app, model, "另一树")
            await support.reached(producer.entered["所属范围"])
            await support.reached(producer.entered["另一树"])
            assert not producer.cancelled
            if action == "interrupt":
                current = await app.start_turn(RunInput("挂住当前Agent", session_id=owner.session_id))
                await support.reached(hold)
                await app.cancel_turn(current.session_id, current.turn_id)
                assert (await current.result())["state"] == "cancelled"
                assert not producer.cancelled
                assert (await support.job_operation(app, "job_observe", owner.session_id, job_id=job_id))["status"] == "running"
            elif action == "dispose_session":
                await app.invoke(action, {"session_id": owner.session_id})
                assert producer.cancelled["所属范围"] == 1 and not producer.cancelled["另一树"]
            elif action == "drain":
                await app.invoke("stop_tree", {"session_id": owner.session_id})
                assert producer.cancelled["所属范围"] == 1 and not producer.cancelled["另一树"]
            else:
                before = len(model.requests)
                await app.aclose()
                assert producer.cancelled["所属范围"] == producer.cancelled["另一树"] == 1
                assert len(model.requests) == before, "关闭不得为任务通知开新模型"
            if action != "aclose":
                assert (await support.job_operation(app, "job_observe", other.session_id, job_id=other_id))["status"] == "running"
        finally:
            release.set()
            producer.release_all()


@pytest.mark.parametrize("behavior", ("cancel_fail", "stubborn"))
@bounded
async def test_ac_jb_012(project, behavior):
    from time import monotonic

    producer, model = support.Producer(), support.ToolDialogue()
    label = "不可合作生产方"
    if behavior == "stubborn":
        producer.is_stubborn.add(label)
    spec = producer.spec(project, model, caller_overlay=[{"op": "replace", "id": "jobs", "plugin": "jobs",
        "config": {"close_timeout_ms": 100}}])
    try:
        async with open_application(spec) as app:
            owner, job_id = await support.start_job(app, model, label, behavior=behavior)
            project_id = (await app.invoke("project_info", {}))["project_id"]
            await support.reached(producer.entered[label])
            began = monotonic()
            try:
                await asyncio.wait_for(app.aclose(), 7)
            except ApplicationError as issue:
                assert issue.code == "job_cleanup_failed"
            else:
                raise AssertionError("未确认资源释放不得假报关闭成功")
            assert monotonic() - began < 7
            producer.release[label].set()
            await support.reached(producer.finished[label])
    except ApplicationError as issue:
        assert issue.code == "job_cleanup_failed"
    finally:
        producer.release_all()
    home, _ = project
    async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
        facts = await support.events(reader, owner.session_id, project_id)
    settled = support.selected(facts, "job/settled")
    assert len(settled) == 1
    if behavior == "stubborn":
        assert settled[0]["producer_reported"] is False and settled[0]["status"] == "failed"


@asynccontextmanager
async def process(configuration, workspace):
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    child = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
        "--jobs-worker", json.dumps(configuration), cwd=workspace, env=environment,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        yield child
    finally:
        if child.returncode is None:
            child.kill()
        await child.communicate()


async def receive(child):
    line = await asyncio.wait_for(child.stdout.readline(), 15)
    assert line, "恢复进程未返回结果：" + (await child.stderr.read()).decode()
    return json.loads(line)


async def worker(configuration):
    project = Path(configuration["home"]), Path(configuration["workspace"])
    producer, model = support.Producer(), support.ToolDialogue()
    async with open_application(producer.spec(project, model)) as app:
        if configuration["action"] == "crash":
            owner, live = await support.start_job(app, model, "崩溃时仍活跃")
            await support.reached(producer.entered["崩溃时仍活跃"])
            _, done = await support.start_job(app, model, "已结算", session_id=owner.session_id, behavior="instant")
            await support.job_operation(app, "job_output", owner.session_id, job_id=done, wait_ms=8000)
            await app.invoke("wait", {"session_id": owner.session_id})
            if configuration.get("pending"):
                _, done = await support.start_job(app, model, "认领前结算", session_id=owner.session_id)
                await support.reached(producer.entered["认领前结算"])
                from dsh_lua.host.project_store import ProjectStore
                original = ProjectStore._append_batch
                import threading
                def freeze_claim(store, headers, rows):
                    if any(row["kind"] == "inbox" and row.get("source", {}).get("job_id") == done for row in rows):
                        print(json.dumps({"owner": owner.session_id, "live": live, "done": done}), flush=True)
                        threading.Event().wait()
                    return original(store, headers, rows)
                ProjectStore._append_batch = freeze_claim
                producer.release["认领前结算"].set()
            else:
                print(json.dumps({"owner": owner.session_id, "live": live, "done": done}), flush=True)
            await asyncio.Event().wait()
        await app.invoke("resume_session", {"session_id": configuration["owner"]})
        assert not model.requests and not producer.calls
        facts = await support.events(app, configuration["owner"])
        refused = []
        for job_id in (configuration["live"], configuration["done"]):
            try:
                await support.job_operation(app, "job_output", configuration["owner"], job_id=job_id)
            except ApplicationError as issue:
                refused.append(issue.code)
        print(json.dumps({"facts": facts, "refused": refused, "requests": model.requests}), flush=True)


@pytest.mark.parametrize("pending", (False, True))
@bounded
async def test_ac_jb_013(project, pending):
    home, workspace = project
    configuration = {"home": str(home), "workspace": str(workspace), "action": "crash", "pending": pending}
    async with process(configuration, workspace) as child:
        durable = await receive(child)
        child.send_signal(signal.SIGKILL)
        await child.wait()
    snapshots = []
    for _ in range(2):
        async with process({**configuration, **durable, "action": "restore"}, workspace) as restored:
            snapshots.append(await receive(restored))
            await restored.wait()
            assert restored.returncode == 0, (await restored.stderr.read()).decode()
    assert snapshots[0] == snapshots[1]
    assert snapshots[0]["refused"] == ["job_not_found", "job_not_found"]
    facts = snapshots[0]["facts"]
    registered = support.selected(facts, "job/registered")
    settled = support.selected(facts, "job/settled")
    assert len(registered) == (3 if pending else 2) and len(settled) == (2 if pending else 1)
    assert any(event["job_id"] == durable["done"] for event in settled)
    if pending:
        pending_events = [event for event in support.selected(facts, "inbox_pending")
                          if event.get("source", {}).get("job_id") == durable["done"]]
        claimed = [event for event in support.selected(facts, "inbox")
                   if event.get("source", {}).get("job_id") == durable["done"]]
        assert len(pending_events) == 1 and not claimed
    assert not snapshots[0]["requests"]


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--jobs-worker":
    asyncio.run(worker(json.loads(sys.argv[2])))
