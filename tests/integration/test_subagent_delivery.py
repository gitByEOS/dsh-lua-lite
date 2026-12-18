"""安装包验证子代理投递、结束语复位及控制工具的调用顺序。"""

import asyncio
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.host.tool_process import ToolProcesses
from dsh_lua.application.turn import TurnDriver


_SPEC = spec_from_file_location(
    "subagent_delivery_helpers", Path(__file__).with_name("test_continuable_subagents.py"))
helpers = module_from_spec(_SPEC)
_SPEC.loader.exec_module(helpers)
compaction = helpers.helpers
installed_wheel = helpers.installed_wheel
project = helpers.project
bounded = helpers.bounded

REPORT = "调查结论及证据：仓库提供Lua插件后端"
CLOSING = "子最终回答：所有证据已核对"


def send(call_id="report", target="lead"):
    return helpers.call(call_id, "send_message", agent=target, message=REPORT)


async def notices(app, root):
    return [event for event in await helpers.facts(app, root.session_id)
            if event["kind"] == "inbox_pending" and event.get("source", {}).get("kind") == "subagent"]


@bounded
async def test_ac_sa_044(project):
    home, workspace = project
    script = helpers.Dialogue(names=("repo_investigator",))
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await helpers.start(app)
        await helpers.wait_tree(app, root.session_id)
        created = await helpers.relation(app, root, "create-repo_investigator")
        assert created["prompt"] == helpers.CHILD_PREFIX + "repo_investigator"
        child = script.children["repo_investigator"][0]
        inputs = [message for message in child["messages"] if message["role"] not in {"developer", "system"}]
        assert len(inputs) == 1 and inputs[0]["role"] == "user"
        assert inputs[0]["text"].startswith("代理「lead」发送消息：\n" + created["prompt"] + "\n\n")
        for phrase in ("结果和相关证据", "完整会话", "最后动作", "直接父代理", "省略最终回答"):
            assert phrase in inputs[0]["text"]
        assert helpers.PRIVATE_ROOT not in str(child["messages"])
        tool = next(tool for tool in script.roots[root.session_id][0]["tools"] if tool["name"] == "subagent")
        for phrase in ("立即返回", "名字", "最终回答", "send_message"):
            assert phrase in tool["description"]
        name = tool["input_schema"]["properties"]["name"]["description"]
        for phrase in ("小写字母", "下划线", "连字符", "32", "lead", "不能中文"):
            assert phrase in name


@pytest.mark.parametrize("scenario", [
    "send-last", "tool-last", "denied-tool", "unknown-tool", "invalid-arguments",
    "failed-send", "sibling", "two-sends", "new-input", "new-activation",
])
@bounded
async def test_ac_sa_045(project, scenario):
    home, workspace = project
    entered, release = asyncio.Event(), asyncio.Event()
    names = ("worker", "sibling") if scenario == "sibling" else ("worker",)

    async def child(request, count, name):
        if name == "sibling":
            return "兄弟接纳消息"
        if count > 1:
            if scenario == "new-input" and count == 2:
                entered.set()
                await release.wait()
            return CLOSING
        read = helpers.call("read", "read_file", name="visible.txt")
        if scenario == "send-last":
            return helpers.batch(read, send())
        if scenario in {"tool-last", "denied-tool"}:
            return helpers.batch(send(), read)
        if scenario == "unknown-tool":
            return helpers.batch(send(), helpers.call("unknown", "unknown_tool"))
        if scenario == "invalid-arguments":
            read["arguments"] = "不是参数记录"
            return helpers.batch(send(), read)
        if scenario == "failed-send":
            return helpers.batch(send(), send("failed-report", target="missing-agent"))
        if scenario == "sibling":
            return helpers.batch(send(target="sibling"))
        if scenario == "two-sends":
            return helpers.batch(send(), send("report-again"))
        return helpers.batch(send())

    script = helpers.Dialogue(names=names, child=child)
    options = {}
    if scenario == "denied-tool":
        options = {
            "catalog_source": """
local catalog = require('profiles.backend')
catalog.plugins.delivery_policy = { setup = function(ctx)
    ctx:provide('permission_policy', function(request)
        return request.operation == 'read_file' and 'deny' or 'allow'
    end)
end }
return catalog
""",
            "caller_overlay": [{"op": "replace", "id": "permission-policy", "plugin": "delivery_policy"}],
        }
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script, **options)) as app:
        root = await helpers.start(app)
        try:
            if scenario == "new-input":
                await helpers.reached(entered)
                await helpers.send(app, root, message="补充核验后再结束")
                release.set()
            await helpers.wait_tree(app, root.session_id)
            initial = await notices(app, root)
            worker = next(event for event in initial if event["source"]["name"] == "worker")
            is_omitted = scenario in {"send-last", "two-sends", "new-activation"}
            assert (CLOSING not in worker["text"]) == is_omitted
            assert ("结束语已省略" in worker["text"]) == is_omitted
            results = [event for event in await helpers.facts(app, (await helpers.relation(app, root))["child_session_id"])
                       if event["kind"] == "tool_result"]
            by_id = {event["call_id"]: event["result"] for event in results}
            if scenario == "denied-tool":
                assert by_id["read"] == {"state": "failed", "code": "permission_denied"}
            if scenario == "unknown-tool":
                assert by_id["unknown"] == {"state": "failed", "code": "unknown_tool"}
            if scenario == "invalid-arguments":
                assert by_id["read"] == {"state": "failed", "code": "invalid_tool_arguments"}
            if scenario == "failed-send":
                assert by_id["report"]["state"] == "succeeded"
                assert by_id["failed-report"]["state"] == "failed"
            if scenario == "new-activation":
                await helpers.send(app, root, message="重新核验")
                await helpers.wait_tree(app, root.session_id)
                later = await notices(app, root)
                assert len(later) == 2 and CLOSING in later[-1]["text"]
        finally:
            release.set()


@bounded
async def test_ac_tl_026(project, monkeypatch):
    home, workspace = project
    entered, release = asyncio.Event(), asyncio.Event()
    message_entered, message_release = asyncio.Event(), asyncio.Event()
    after_entered = asyncio.Event()
    forward = ToolProcesses.apply
    run_tool = TurnDriver._run_tool
    order = []

    async def held_message(self, request, timing):
        if request.get("id") == "report":
            message_entered.set()
            await message_release.wait()
        return await run_tool(self, request, timing)

    async def held(self, operation, arguments):
        if operation == "read_file":
            order.append(arguments["name"])
            if arguments["name"] == "before.txt":
                entered.set()
                await release.wait()
            if arguments["name"] == "after.txt":
                after_entered.set()
        return await forward(self, operation, arguments)

    for name in ("before.txt", "after.txt", "parallel-a.txt", "parallel-b.txt"):
        (workspace / name).write_text(name, encoding="utf-8")

    async def child(request, count, name):
        if count > 1:
            return CLOSING
        return helpers.batch(
            helpers.call("before", "read_file", name="before.txt"), send(),
            helpers.call("after", "read_file", name="after.txt"))

    script = helpers.Dialogue(child=child)
    monkeypatch.setattr(ToolProcesses, "apply", held)
    monkeypatch.setattr(TurnDriver, "_run_tool", held_message)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await helpers.start(app)
        try:
            await helpers.reached(entered)
            root_events = await helpers.facts(app, root.session_id)
            assert not any(event.get("source", {}).get("sender_name") == "worker" for event in root_events)
            assert order == ["before.txt"] and not message_entered.is_set()
            release.set()
            await helpers.reached(message_entered)
            assert not after_entered.is_set()
            message_release.set()
            await helpers.wait_tree(app, root.session_id)
            assert order == ["before.txt", "after.txt"]
            results = helpers.tool_results(script.children["worker"][-1])
            assert [message["tool_call_id"] for message in results] == ["before", "report", "after"]
            assert all(message["result"]["state"] == "succeeded" for message in results)
        finally:
            release.set()
            message_release.set()

    parallel_entered = set()
    both = asyncio.Event()

    async def parallel(self, operation, arguments):
        parallel_entered.add(arguments["name"])
        if len(parallel_entered) == 2:
            both.set()
        await helpers.reached(both)
        return await forward(self, operation, arguments)

    requests = []

    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            yield helpers.batch(*(helpers.call(name.replace(".", "-"), "read_file", name=name)
                                  for name in ("parallel-a.txt", "parallel-b.txt")))
        else:
            yield "独立读取仍并发"

    monkeypatch.setattr(ToolProcesses, "apply", parallel)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=model)) as app:
        root = await app.start_turn(RunInput("并行读取"))
        assert (await root.result())["text"] == "独立读取仍并发"
        assert len(parallel_entered) == 2


@pytest.mark.parametrize("mode", ["embedded", "cli"])
@bounded
async def test_ac_sa_046(project, mode):
    home, workspace = project
    if mode == "cli":
        await cli_latest_result(home, workspace)
        return
    report_written, finish_child = asyncio.Event(), asyncio.Event()
    root_id = None

    async def child(request, count, name):
        if count == 1:
            return helpers.batch(send())
        await report_written.wait()
        await finish_child.wait()
        return CLOSING

    async def root_reply(request, count):
        if count == 1:
            return helpers.batch(helpers.spawn())
        if any(message.get("source", {}).get("kind") == "subagent" for message in request["messages"]):
            return "收到"
        if REPORT in helpers.text(request):
            report_written.set()
            return REPORT
        return "等待子核验"

    script = helpers.Dialogue(child=child, root=root_reply)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script)) as app:
        root = await helpers.start(app)
        root_id = root.session_id
        try:
            await helpers.reached(report_written)
            events = await helpers.facts(app, root_id)
            while not any(event["kind"] == "assistant" and event["text"] == REPORT for event in events):
                observed = await app.invoke("observe", {"session_id": root_id, "after_event_id": 0})
                events = observed["events"]
            finish_child.set()
            final = await helpers.wait_tree(app, root_id)
            assert final["text"] == "收到"
            events = await helpers.facts(app, root_id)
            answers = [event for event in events if event["kind"] == "assistant"]
            report = next(event for event in answers if event["text"] == REPORT)
            assert answers[-1]["text"] == "收到" and report["turn_id"] != final["turn_id"]
            assert answers[-1]["turn_id"] == final["turn_id"]
            notice = (await notices(app, root))[-1]
            assert "结束语已省略" in notice["text"] and "再发送消息" in notice["text"]
        finally:
            finish_child.set()


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled", "one-shot"])
@bounded
async def test_ac_sa_046_terminal_notice(project, outcome):
    home, workspace = project
    entered, release = asyncio.Event(), asyncio.Event()

    async def child(request, count, name):
        if outcome == "failed":
            raise RuntimeError("模型不可用")
        if outcome == "cancelled":
            entered.set()
            await release.wait()
        return CLOSING

    options = {}
    if outcome == "one-shot":
        options = {"catalog_source": helpers.ONE_SHOT_CATALOG, "caller_overlay": [{
            "op": "replace", "id": "subagent-spawn-in-process", "plugin": "one-shot-provider"}]}
    script = helpers.Dialogue(child=child)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                model_transport=script, **options)) as app:
        root = await helpers.start(app)
        try:
            if outcome == "cancelled":
                await helpers.reached(entered)
                child_id = (await helpers.relation(app, root))["child_session_id"]
                assert await app.invoke("interrupt_agent", {"session_id": child_id})
                release.set()
            await helpers.wait_tree(app, root.session_id)
            notice = (await notices(app, root))[-1]
            expected = "succeeded" if outcome == "one-shot" else outcome
            assert notice["source"]["state"] == expected
            if outcome in {"failed", "cancelled"}:
                assert "未完成" in notice["text"] and notice["source"]["code"] in notice["text"]
            elif outcome == "one-shot":
                assert "不能接收后续消息" in notice["text"]
                tool = next(tool for tool in script.roots[root.session_id][0]["tools"]
                            if tool["name"] == "subagent")
                assert "只执行一次任务" in tool["description"] and "send_message" not in tool["description"]
                assert "结果和相关证据" in helpers.text(script.children["worker"][0])
            else:
                assert "再发送消息" in notice["text"] and CLOSING in notice["text"]
        finally:
            release.set()


async def cli_latest_result(home, workspace):
    prompt, child_prompt = "请求最终结果核验046", "独立子投递核验046"
    parent_reported = asyncio.Event()
    requests = []

    async def respond(payload, writer, reader):
        requests.append(deepcopy(payload))
        body = compaction.content_text(payload)
        outputs = {item["call_id"] for item in payload["input"] if item.get("type") == "function_call_output"}
        if child_prompt in body and prompt not in body:
            assert "结果和相关证据" in body
            if "report046" not in outputs:
                await compaction.sse(writer, compaction.tool_completed("report046", "send_message",
                    {"agent": "lead", "message": REPORT}))
            else:
                await helpers.reached(parent_reported)
                await compaction.sse(writer, compaction.completed(CLOSING))
        elif "spawn046" not in outputs:
            await compaction.sse(writer, compaction.tool_completed("spawn046", "subagent",
                {"name": "repo_investigator", "description": "核对结果投递", "prompt": child_prompt}))
        elif "结束语已省略" in body:
            await compaction.sse(writer, compaction.completed("收到"))
        elif REPORT in body:
            await compaction.sse(writer, compaction.completed(REPORT))
            parent_reported.set()
        else:
            await compaction.sse(writer, compaction.completed("等待子核验"))

    executable = Path(os.environ.get("DSH_LUA_EXECUTABLE", str(Path(sys.executable).with_name("dsh-lua"))))
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"DSH_BASE_URL", "DSH_API_KEY", "MODEL", "EFFORT", "PYTHONPATH", "PYTHONHOME",
                                  "DSH_MAX_STEPS", "DSH_LUA_HOME", "DSH_LUA_CONFIG"}}
    async with compaction.gateway(respond) as (endpoint, _):
        environment.update(DSH_BASE_URL=endpoint.removesuffix("/v1/responses"), DSH_API_KEY="local-test",
                           MODEL="delivery-loopback[16384]", EFFORT="high", DSH_LUA_HOME=str(home))
        process = await asyncio.create_subprocess_exec(str(executable), "run", "--workspace", str(workspace),
            "--format", "jsonl", "--", prompt, cwd=workspace, env=environment,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
            assert process.returncode == 0, (stdout.decode(), stderr.decode())
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    frames = [json.loads(line) for line in stdout.splitlines()]
    assert frames[0]["kind"] == "accepted" and frames[-1]["kind"] == "result"
    assert len([frame for frame in frames if frame["kind"] == "result"]) == 1
    assert frames[-1]["text"] == "收到" and frames[-1]["state"] == "succeeded"
    root_id = frames[0]["session_id"]
    answers = [frame["event"] for frame in frames if frame["kind"] == "event"
               and frame["event"]["kind"] == "assistant" and frame["event"]["session_id"] == root_id]
    assert any(answer["text"] == REPORT for answer in answers)
    assert answers[-1]["text"] == "收到" and answers[-1]["turn_id"] == frames[-1]["turn_id"]
