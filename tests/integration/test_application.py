import asyncio
from functools import wraps

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from pathlib import Path
import pytest


@pytest.fixture(autouse=True)
def installed_wheel():
    from importlib.metadata import distribution
    import json
    import dsh_lua
    assert "site-packages" in Path(dsh_lua.__file__).parts
    direct = json.loads(distribution("dsh-lua").read_text("direct_url.json"))
    assert not direct.get("dir_info", {}).get("editable")


def persistence_bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


@persistence_bounded
async def test_ac_ap_008(tmp_path):
    entered = asyncio.Event()
    home = tmp_path / "project-home"

    async def model(_):
        entered.set()
        await asyncio.Event().wait()
        yield "不应成功"

    async with open_application(ApplicationSpec(project_home=home, model_transport=model)) as app:
        handle = await app.start_turn(RunInput("关闭必须先持久结算"))
        await entered.wait()
        info = await app.invoke("project_info", {})
        await app.aclose()
    async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
        history = await reader.invoke("read_session", {"project_id": info["project_id"], "session_id": handle.session_id})
    terminals = [event for event in history["events"] if event["kind"] == "terminal"]
    assert len(terminals) == 1 and terminals[0]["state"] == "cancelled"


@persistence_bounded
async def test_ac_ap_013(tmp_path, monkeypatch):
    from importlib.util import module_from_spec, spec_from_file_location
    import json
    from dsh_lua.host.tool_pool import ToolPool
    from dsh_lua.application.turn import TurnDriver
    helpers_spec = spec_from_file_location("application_cli_history", Path(__file__).with_name("test_cli_persistence.py"))
    helpers = module_from_spec(helpers_spec)
    helpers_spec.loader.exec_module(helpers)

    async with helpers.recorded_tree(tmp_path) as data:
        home, project, root, child = (data[key] for key in ("home", "project", "root", "child"))
        async def forbidden(*args, **kwargs):
            raise AssertionError("只读历史不得启动模型或worker")
        monkeypatch.setattr(ToolPool, "_spawn", forbidden)
        monkeypatch.setattr(TurnDriver, "_open_model", forbidden)
        async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
            listing = await reader.invoke("list_sessions", {"project_id": project})
            assert {item["session_id"] for item in listing["sessions"]} == {root, child}
            cli_listing = await helpers.result(home, "history", "list", "--project", project, "--format", "jsonl")
            assert cli_listing["sessions"] == listing["sessions"]
            for session in (root, child):
                facts = await reader.invoke("read_session", {"project_id": project, "session_id": session})
                cli_facts = await helpers.result(home, "history", "show", "--project", project,
                                                "--session", session, "--format", "jsonl")
                assert cli_facts["events"] == facts["events"] and cli_facts["header"] == facts["header"]
            exported = await reader.invoke("export_transcript", {"project_id": project, "root_session_id": root, "max_bytes": 1000000})
            manifest = json.loads(Path(exported["path"], "manifest.json").read_text())
            assert manifest["root_session_id"] == root
            assert listing["sessions"] == (await reader.invoke("list_sessions", {"project_id": project}))["sessions"]


@persistence_bounded
async def test_ac_ap_014(tmp_path):
    import json
    import os
    import sys

    script = """
import asyncio, json, sys
from pathlib import Path
from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application

async def run():
    data = json.loads(sys.argv[1])
    calls = []
    async def model(request):
        calls.append(request)
        first = request['messages'][0]
        if first.get('source', {}).get('kind') == 'agent-message':
            assert first['text'].split('\\n\\n', 1)[0] == '代理「lead」发送消息：\\n独立子011'
            yield '子答案011'
        elif data['phase'] == 'create' and len([item for item in request['messages'] if item['role'] != 'developer']) == 1:
            yield {'kind': 'tool_calls', 'calls': [{'id': 'child011', 'name': 'subagent',
                'arguments': {'description': '记录子来源', 'prompt': '独立子011', 'name': 'child011'}}]}
        else:
            yield '根答案011'
    spec = ApplicationSpec(project_home=Path(data['home']), model_transport=model)
    async with open_application(spec) as app:
        if data['phase'] == 'create':
            turn = await app.start_turn(RunInput('根原文011'))
            await app.invoke('wait', {'session_id': turn.session_id})
            source = await app.invoke('get_delegation', {'parent_session_id': turn.session_id,
                'parent_turn_id': turn.turn_id, 'call_id': 'child011'})
            return {'root': turn.session_id, 'turn': turn.turn_id, 'child': source['child_session_id']}
        turn = await app.start_turn(RunInput('新用户输入011', session_id=data['root']))
        result = await turn.result()
        assert result['state'] == 'succeeded' and turn.turn_id != data['turn']
        assert next(item for item in reversed(calls[0]['messages']) if item['role'] == 'user') == {'role': 'user', 'text': '新用户输入011'}
        assert any(item.get('text') == '根原文011' for item in calls[0]['messages'])
        assert any(item.get('text') == '根答案011' for item in calls[0]['messages'])
        count = len(calls)
        try:
            await app.start_turn(RunInput('禁止续子', session_id=data['child']))
        except ApplicationError as error:
            assert error.code == 'subagent_not_resumable'
        else:
            raise AssertionError('子会话不能作为根续聊')
        assert len(calls) == count
        return {'root': turn.session_id, 'state': result['state']}
print(json.dumps(asyncio.run(run()), ensure_ascii=False))
"""
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

    async def process(data):
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, json.dumps(data), cwd=tmp_path, env=environment,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await child.communicate()
            assert child.returncode == 0, stderr.decode()
            return json.loads(stdout)
        finally:
            if child.returncode is None:
                child.kill()
                await child.communicate()

    data = {"home": str(tmp_path / "home")}
    first = await process({**data, "phase": "create"})
    later = await process({**data, **first, "phase": "continue"})
    assert later == {"root": first["root"], "state": "succeeded"}


@persistence_bounded
async def test_ac_ap_015(tmp_path):
    home = tmp_path / "home"
    async def model(_):
        yield "正文"
    projects = []
    for name in ("first", "second"):
        workspace = tmp_path / name
        workspace.mkdir()
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace, model_transport=model)) as app:
            run = await app.start_turn(RunInput(name))
            await run.result()
            projects.append(((await app.invoke("project_info", {}))["project_id"], run.session_id))
    async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
        snapshots = [await reader.invoke("read_session", {"project_id": project, "session_id": session})
                     for project, session in projects]
        directories = sorted(path.name for path in (home / "projects").iterdir())
        for operation, payload, code in (
            ("read_session", {"project_id": projects[1][0], "session_id": projects[0][1]}, "session_not_found"),
            ("list_sessions", {"project_id": projects[0][0], "unknown": True}, "invalid_request"),
            ("read_events", {"project_id": projects[0][0], "session_id": projects[0][1], "after_seq": -1, "limit": 10}, "invalid_request"),
        ):
            with pytest.raises(ApplicationError) as issue:
                await reader.invoke(operation, payload)
            assert issue.value.code == code
        assert snapshots == [await reader.invoke("read_session", {"project_id": project, "session_id": session})
                             for project, session in projects]
        assert directories == sorted(path.name for path in (home / "projects").iterdir())
        assert all(event.get("text") not in {"first", "second"} or event.get("session_id") == projects[index][1]
                   for index, snapshot in enumerate(snapshots) for event in snapshot["events"])


def bounded(test):
    @wraps(test)
    def run():
        return asyncio.run(asyncio.wait_for(test(), timeout=5))
    return run


def provider(service, body):
    return f"""
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins.custom = {{ setup = function(ctx)
    ctx:provide('{service}', function(request) {body} end)
end }}
return catalog
"""


async def expect_error(code, operation):
    try:
        await operation
    except ApplicationError as issue:
        assert issue.code == code
    else:
        raise AssertionError(f"应拒绝请求：{code}")


@bounded
async def test_ac_ap_001():
    spec = ApplicationSpec(catalog_source=provider("llm", "return request.messages[1].text .. '，你好'"),
                           caller_overlay=[{"op": "replace", "id": "llm", "plugin": "custom"}])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput(prompt="嵌入调用"))
        assert (await handle.result())["text"] == "嵌入调用，你好"


@bounded
async def test_session_history_and_late_observation_are_isolated():
    messages = []

    async def model(request):
        messages.append(request["messages"])
        yield "你好"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        first = await app.start_turn(RunInput(prompt="开场"))
        assert (await first.result())["text"] == "你好"
        next_turn = await app.start_turn(RunInput(prompt="继续", session_id=first.session_id))
        assert (await next_turn.result())["state"] == "succeeded"
        assert [item for item in messages[1] if item["role"] not in {"developer", "system"}] == [{"role": "user", "text": "开场"},
                               {"role": "assistant", "text": "你好"},
                               {"role": "user", "text": "继续"}]
        frames = [frame async for frame in first.frames()]
        assert {frame["turn_id"] for frame in frames} == {first.turn_id}
        facts = [frame["event_id"] for frame in frames if "event_id" in frame]
        assert facts == sorted(set(facts))
        assert [frame["kind"] for frame in frames if "event_id" in frame] == [
            "accepted", "input", "step_start", "team/mode", "permission", "model_input", "model_output", "step_end", "assistant", "terminal",
        ]


@bounded
async def test_ac_ap_002():
    async def run(label):
        seen = []

        async def record(request):
            seen.append(request["messages"])
            return label

        source = provider("llm", f"return host.await('model_{label}', request)")
        spec = ApplicationSpec(catalog_source=source, host_operations={f"model_{label}": record},
                               caller_overlay=[{"op": "replace", "id": "llm", "plugin": "custom"}])
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput(prompt=f"你好，{label}"))
            assert (await handle.result())["text"] == label
        assert [[item for item in messages if item["role"] not in {"developer", "system"}] for messages in seen] == [[{"role": "user", "text": f"你好，{label}"}]]

    await asyncio.gather(run("甲"), run("乙"))


@persistence_bounded
async def test_ac_ap_003(tmp_path):
    async def instance(label):
        source = """
local catalog = require('profiles.backend')
catalog.plugins.instance_tool = { inject = { tools = true }, setup = function(ctx)
    ctx.tools:register(ctx, { name = 'instance_value', description = '读取本实例标记',
        input_schema = { type = 'object', properties = {}, additionalProperties = false },
        executor = { module = 'tools.instance_value', export = 'run' } })
end }
catalog.plugins.instance_policy = { setup = function(ctx)
    ctx:provide('permission_policy', function() return 'allow' end)
end }
return catalog
"""
        seen = []
        async def model(request):
            results = [item for item in request['messages'] if item.get('role') == 'tool']
            if results:
                seen.append(results[-1]['result']['value']['label'])
                yield label
            else:
                yield {'kind': 'tool_calls', 'calls': [{'id': 'same-call', 'name': 'instance_value', 'arguments': {}}]}
        module = 'return { run = function() return { state = "succeeded", value = { label = ' + repr(label) + ' } } end }'
        spec = ApplicationSpec(project_home=tmp_path / label, catalog_source=source, model_transport=model,
            tool_modules={'tools.instance_value': module}, caller_overlay=[
                {'op': 'add', 'id': 'instance-tool', 'plugin': 'instance_tool'},
                {'op': 'replace', 'id': 'permission-policy', 'plugin': 'instance_policy'}])
        async with open_application(spec) as app:
            run = await app.start_turn(RunInput('同名工具只属于本实例'))
            assert (await run.result())['text'] == label
        assert seen == [label]
    await asyncio.gather(instance('first'), instance('second'))


@bounded
async def test_ac_ap_004():
    async def model(_):
        yield "无需消费者"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="测试"))
        assert (await handle.result())["text"] == "无需消费者"


@bounded
async def test_ac_ap_005():
    finish = asyncio.Event()

    async def model(_):
        yield "首段"
        await finish.wait()
        yield "末段"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="输出"))
        frames = handle.frames()
        try:
            async for frame in frames:
                if frame["kind"] == "preview":
                    assert frame["text"] == "首段"
                    break
            else:
                raise AssertionError("终态前未收到首帧")
            await frames.aclose()
        finally:
            finish.set()
        result = await handle.result()
        assert result["text"] == "首段末段"
        trace = result["trace"]
        assert trace["duration_ms"] >= trace["model_steps"][0]["duration_ms"]
        assert "first_text_ms" in trace["model_steps"][0]
        result["trace"]["model_steps"].clear()
        assert len((await handle.result())["trace"]["model_steps"]) == 1


@bounded
async def test_ac_ap_006():
    finish = asyncio.Event()
    calls = []

    async def model(request):
        calls.append(request)
        await finish.wait()
        yield "完成"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="首轮"))
        try:
            await expect_error("session_busy", app.start_turn(RunInput(prompt="次轮", session_id=handle.session_id)))
            await expect_error("session_not_found", app.start_turn(RunInput(prompt="串会话", session_id="不存在")))
        finally:
            finish.set()
        assert (await handle.result())["state"] == "succeeded"
    assert len(calls) == 1


@bounded
async def test_ac_ap_007():
    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def model(_):
        try:
            entered.set()
            await asyncio.Future()
            yield "不应输出"
        finally:
            cleaning.set()
            await release.wait()

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="请等待"))
        await entered.wait()
        close = asyncio.create_task(app.aclose())
        try:
            await cleaning.wait()
            await expect_error("application_closed", app.start_turn(RunInput(prompt="不得接纳")))
            assert not close.done()
        finally:
            release.set()
        await close
        assert (await handle.result())["state"] == "cancelled"


@bounded
async def test_ac_ap_009():
    calls = []

    async def model(_):
        calls.append(True)
        yield "执行"

    spec = ApplicationSpec(catalog_source=provider("permission_policy", "return 'requires_approval'"),
                           caller_overlay=[{"op": "replace", "id": "permission-policy", "plugin": "custom"}],
                           model_transport=model)
    async with open_application(spec) as app, open_application(spec) as other:
        for decision in ("deny", "allow", "cancel"):
            handle = await app.start_turn(RunInput(prompt="审批"))
            frames = handle.frames()
            async for frame in frames:
                if frame["kind"] == "approval_requested":
                    break
            else:
                raise AssertionError("未收到审批")
            if decision == "deny":
                await frames.aclose()
            request = frame["request_id"]
            assert (await app.get_approval(request))["turn_id"] == handle.turn_id
            assert await other.get_approval(request) is None
            assert not await other.respond_approval(request, "allow")
            if decision == "cancel":
                assert await app.cancel_turn(handle.session_id, handle.turn_id)
                assert not await app.cancel_turn(handle.session_id, handle.turn_id)
            else:
                assert await app.respond_approval(request, decision)
            assert not await app.respond_approval(request, "allow")
            assert await app.get_approval(request) is None
            result = await handle.result()
            assert result["state"] == {"deny": "failed", "allow": "succeeded", "cancel": "cancelled"}[decision]
            if decision == "deny":
                assert result["code"] == "permission_denied"
                assert calls == []
            else:
                remaining = [frame async for frame in frames]
                resolutions = [frame for frame in remaining if frame["kind"] == "approval_resolved"]
                assert len(resolutions) == 1
                assert resolutions[0]["decision"] == ("cancelled" if decision == "cancel" else "allow")
                assert resolutions[0]["request_id"] == request
                assert resolutions[0]["event_id"] < remaining[-1]["event_id"]
        assert calls == [True]


@bounded
async def test_cancelled_result_waiter_does_not_cancel_turn():
    entered, release = asyncio.Event(), asyncio.Event()

    async def model(_):
        entered.set()
        await release.wait()
        yield "正常结算"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="等待"))
        waiter = asyncio.create_task(handle.result())
        await entered.wait()
        waiter.cancel()
        try:
            await waiter
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("等待者应被取消")
        release.set()
        assert (await handle.result())["text"] == "正常结算"


@bounded
async def test_policy_denies_before_model_side_effect():
    calls = []

    async def model(request):
        calls.append(request)
        yield "不得执行"

    spec = ApplicationSpec(catalog_source=provider("permission_policy", "return 'deny'"),
                           caller_overlay=[{"op": "replace", "id": "permission-policy", "plugin": "custom"}],
                           model_transport=model)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput(prompt="禁止"))
        assert (await handle.result())["code"] == "permission_denied"
        frames = [frame async for frame in handle.frames()]
        assert [frame["kind"] for frame in frames] == ["accepted", "input", "step_start", "team/mode", "permission", "step_end", "terminal"]
        assert frames[4]["decision"] == "deny"
        assert calls == []


@bounded
async def test_missing_provider_rejects_boot():
    spec = ApplicationSpec(caller_overlay=[{"op": "remove", "id": "permission-policy"}])
    try:
        async with open_application(spec):
            raise AssertionError("缺少权限提供方不应启动")
    except ApplicationError as issue:
        assert issue.code == "assembly_not_ready"
        assert "permission_policy" in str(issue.details)


@bounded
async def test_transport_failure_releases_session_without_replay():
    attempts = []

    async def model(request):
        attempts.append(request["messages"])
        if len(attempts) == 1:
            yield "仅预览"
            raise RuntimeError("私有错误")
        yield "成功"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        failed = await app.start_turn(RunInput(prompt="首次"))
        assert (await failed.result())["code"] == "host_operation_failed"
        recovered = await app.start_turn(RunInput(prompt="重试", session_id=failed.session_id))
        assert (await recovered.result())["text"] == "成功"
        assert [item for item in attempts[-1] if item["role"] not in {"developer", "system"}] == [{"role": "user", "text": "首次"}, {"role": "user", "text": "重试"}]


def task010_bounded(test):
    @wraps(test)
    def run():
        return asyncio.run(asyncio.wait_for(test(), timeout=15))
    return run


def task010_model(child_entered, child_release, resumed, resumed_release):
    async def model(request):
        first = request["messages"][0]
        if first.get("source", {}).get("kind") == "agent-message":
            assert first["text"].split("\n\n", 1)[0] == "代理「lead」发送消息：\n独立任务010"
            child_entered.set()
            await child_release.wait()
            yield "子原始正文010"
            return
        inbox = [message for message in request["messages"]
                 if message.get("source", {}).get("kind") == "subagent"]
        results = [message for message in request["messages"] if message["role"] == "tool"]
        if inbox:
            resumed.set()
            await resumed_release.wait()
            yield "父自动后续轮010"
        elif results:
            assert results[0]["result"] == {
                "state": "succeeded", "value": {"kind": "activation", "name": "channel010"},
            }
            yield "父首轮010"
        else:
            yield {"kind": "tool_calls", "calls": [{"id": "channel010", "name": "subagent", "arguments": {
                "description": "独立验证渠道", "prompt": "独立任务010", "name": "channel010",
            }}]}
    return model


@task010_bounded
async def test_ac_ap_011():
    child_entered, child_release = asyncio.Event(), asyncio.Event()
    resumed, resumed_release = asyncio.Event(), asyncio.Event()
    model = task010_model(child_entered, child_release, resumed, resumed_release)
    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput("旧轮观察边界010"))
        try:
            await asyncio.wait_for(child_entered.wait(), 3)
            assert (await handle.result())["text"] == "父首轮010"
            child_release.set()
            await asyncio.wait_for(resumed.wait(), 3)
            resumed_release.set()
            final = await app.invoke("wait", {"session_id": handle.session_id})
            assert final["turn_id"] != handle.turn_id
            old = [frame async for frame in handle.frames()]
            assert {frame["turn_id"] for frame in old} == {handle.turn_id}
            assert len([frame for frame in old if frame["kind"] == "terminal"]) == 1
            assert old[-1]["kind"] == "terminal"
            assert not any(frame["kind"] in ("inbox", "subagent_completed") for frame in old)
            observed = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": 0})
            assert observed["is_settled"]
            events = observed["events"]
            assert any(frame["kind"] == "inbox" and frame["turn_id"] != handle.turn_id
                       and frame.get("source", {}).get("kind") == "subagent" for frame in events)
            assert any(frame["turn_id"] == final["turn_id"] for frame in events)
            assert all(frame["root_session_id"] == handle.session_id for frame in events)
        finally:
            child_release.set()
            resumed_release.set()


@task010_bounded
async def test_ac_ap_012():
    child_entered, child_release = asyncio.Event(), asyncio.Event()
    resumed, resumed_release = asyncio.Event(), asyncio.Event()
    unrelated_entered, unrelated_release = asyncio.Event(), asyncio.Event()
    tree_model = task010_model(child_entered, child_release, resumed, resumed_release)

    async def model(request):
        if request["messages"][0]["text"] == "无关根树010":
            unrelated_entered.set()
            await unrelated_release.wait()
            yield "无关树完成010"
            return
        async for chunk in tree_model(request):
            yield chunk

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        unrelated = await app.start_turn(RunInput("无关根树010"))
        await unrelated_entered.wait()
        handle = await app.start_turn(RunInput("等待整树010"))
        try:
            await asyncio.wait_for(child_entered.wait(), 3)
            await handle.result()
            observer = handle.frames()
            await anext(observer)
            await observer.aclose()
            waiter = asyncio.create_task(app.invoke("wait", {"session_id": handle.session_id}))
            pending = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": 0})
            assert not pending["is_settled"] and not waiter.done()
            child_release.set()
            await asyncio.wait_for(resumed.wait(), 3)
            assert not waiter.done()
            resumed_release.set()
            result = await waiter
            assert result["text"] == "父自动后续轮010"
            assert result["root_session_id"] == handle.session_id
            assert result["turn_id"] != handle.turn_id
            observed = await app.invoke("observe", {"session_id": handle.session_id,
                                                    "after_event_id": pending["cursor"]})
            assert observed["is_settled"]
            assert any(frame["turn_id"] == result["turn_id"] for frame in observed["events"])
            assert all(frame["root_session_id"] == handle.session_id for frame in observed["events"])
            other_state = await app.invoke("observe", {"session_id": unrelated.session_id, "after_event_id": 0})
            assert not other_state["is_settled"]
            assert all(frame["root_session_id"] == unrelated.session_id for frame in other_state["events"])
            unrelated_release.set()
            assert (await unrelated.result())["text"] == "无关树完成010"
        finally:
            child_release.set()
            resumed_release.set()
            unrelated_release.set()
