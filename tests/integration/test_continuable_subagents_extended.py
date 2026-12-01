"""安装版续聊扩展验收：子压缩冷重放与真实命令行来源脱敏。"""

import asyncio
import base64
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application


_HELPER_SPEC = spec_from_file_location(
    "continuable_extended_helpers", Path(__file__).with_name("test_continuable_subagents.py"))
helpers = module_from_spec(_HELPER_SPEC)
_HELPER_SPEC.loader.exec_module(helpers)
installed_wheel = helpers.installed_wheel
project = helpers.project
bounded = helpers.bounded
compaction = helpers.helpers

SUMMARY = "子摘要：先前工具和旧图核验已完成，不得重复执行"
LATEST = "压缩后本轮原子输入必须保留：latest-message-035"
FOLLOWUP = "同子续聊必须引用压缩摘要：followup-message-035"
COLD = "冷恢复后必须沿用摘要和同一身份：cold-message-035"
FIRST_ANSWER = "子首轮核验原文：first-answer-035"
COMPACTED_ANSWER = "子压缩本轮完成：compacted-answer-035"
FOLLOWUP_ANSWER = "子继续核验完成：followup-answer-035"


def assert_pairing(request, *call_ids):
    messages = request["messages"]
    for call_id in call_ids:
        index = next(index for index, message in enumerate(messages)
                     if any(call["id"] == call_id for call in message.get("tool_calls", [])))
        calls = messages[index]["tool_calls"]
        results = messages[index + 1:index + 1 + len(calls)]
        assert [message.get("tool_call_id") for message in results] == [call["id"] for call in calls]
        assert all(message["role"] == "tool" and message["result"]["state"] == "succeeded"
                   for message in results)


def images(request):
    return [base64.b64decode(image["data"], validate=True)
            for message in request["messages"] for image in message.get("images", [])]


@bounded
async def test_ac_sa_035(project):
    """真实Lua完成子压缩，已settle续聊与另解释器冷重放保留同一表面。"""
    from dsh_lua.host.model_http import ModelGatewayError
    from dsh_lua import read_model_request

    home, workspace = project
    (workspace / "old.png").write_bytes(compaction.PNG_A)
    (workspace / "current.png").write_bytes(compaction.PNG_B)
    requests, child_requests, summaries = [], [], []
    root_id = None
    overflowed = False

    async def model(request):
        nonlocal overflowed
        captured = deepcopy(request)
        requests.append(captured)
        if request.get("purpose") == "compaction":
            summaries.append(captured)
            yield SUMMARY
            return
        if request["session_id"] == root_id or helpers.PRIVATE_ROOT in helpers.text(request):
            if not helpers.tool_results(request) and not any(message.get("source") for message in request["messages"]):
                yield helpers.batch(helpers.spawn())
            else:
                yield "父完成核验"
            return
        child_requests.append(captured)
        assert helpers.PRIVATE_ROOT not in helpers.text(request)
        if len(child_requests) == 1:
            yield helpers.batch(
                helpers.call("read-original-035", "read_file", name="visible.txt"),
                helpers.call("image-original-035", "read_image", file_path="old.png"))
            return
        latest_input = next(message for message in reversed(request["messages"]) if message["role"] == "user")
        if LATEST in latest_input.get("text", ""):
            if not any(message.get("tool_call_id") == "read-retained-035" for message in request["messages"]):
                yield helpers.batch(
                    helpers.call("read-retained-035", "read_file", name="visible.txt"),
                    helpers.call("image-retained-035", "read_image", file_path="current.png"))
                return
            if not overflowed:
                overflowed = True
                raise ModelGatewayError("context_window_exceeded")
            yield COMPACTED_ANSWER
            return
        yield FOLLOWUP_ANSWER if FOLLOWUP in helpers.text(request) else FIRST_ANSWER

    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                                                max_context=16384, model_transport=model)) as app:
        root = await app.start_turn(RunInput(helpers.PRIVATE_ROOT))
        root_id = root.session_id
        assert (await root.result())["state"] == "succeeded"
        await helpers.wait_tree(app, root_id)
        child_id = (await helpers.relation(app, root))["child_session_id"]
        original = await helpers.facts(app, child_id)
        original_parent = await helpers.facts(app, root_id)
        latest_id = await helpers.send(app, root, message=LATEST)
        await helpers.wait_tree(app, root_id)
        assert overflowed and summaries
        assert len({request["compaction_id"] for request in summaries}) == 1
        for summary_request in summaries:
            assert summary_request["session_id"] == child_id
            assert summary_request["purpose"] == "compaction" and summary_request["max_output_tokens"] == 2048
            assert not summary_request.get("tools") and helpers.PRIVATE_ROOT not in helpers.text(summary_request)
        summarized = compaction.encoded(summaries)
        assert all(value in summarized for value in ("read-original-035", "image-original-035", FIRST_ANSWER))
        assert_pairing(child_requests[1], "read-original-035", "image-original-035")
        assert [image for request in summaries for image in images(request)] == [compaction.PNG_A]
        retried = child_requests[-1]
        assert_pairing(retried, "read-retained-035", "image-retained-035")
        assert images(retried) == [compaction.PNG_B]
        retained = next(message for message in retried["messages"] if LATEST in message.get("text", ""))
        failed = child_requests[-2]
        assert retained == next(message for message in failed["messages"] if LATEST in message.get("text", ""))
        assert retained["source"]["message_id"] == latest_id
        assert retained["source"]["sender_session_id"] == root_id
        assert retained["source"]["target_session_id"] == child_id
        assert SUMMARY in helpers.text(retried) and FIRST_ANSWER not in helpers.text(retried)
        await helpers.send(app, root, message=FOLLOWUP)
        await helpers.wait_tree(app, root_id)
        continued = child_requests[-1]
        assert continued["session_id"] == child_id
        assert all(value in helpers.text(continued) for value in (SUMMARY, LATEST, COMPACTED_ANSWER, FOLLOWUP))
        assert_pairing(continued, "read-retained-035", "image-retained-035")
        events = await helpers.facts(app, child_id)
        assert events[:len(original)] == original
        for kind in ("compaction/start", "compaction/summary", "compaction/replace", "compaction/end"):
            assert len(helpers.selected(events, kind)) == 1
        assert helpers.selected(events, "compaction/end")[0]["state"] == "succeeded"
        assert len(helpers.selected(events, "activation_created")) == 3
        parent = await helpers.facts(app, root_id)
        assert [event for event in helpers.selected(parent, "tool_result") if event.get("name") == "subagent"] == [
            event for event in helpers.selected(original_parent, "tool_result") if event.get("name") == "subagent"]
        project_id = (await app.invoke("project_info", {}))["project_id"]
        summary_event = next(event for event in helpers.selected(events, "model_input")
                             if event.get("purpose") == "compaction"
                             and any(message.get("images") for message in event["messages"]))
        rebuilt = await read_model_request(home, project_id, summary_event["event_id"])
        assert images(rebuilt["request"]) == [compaction.PNG_A]

    configuration = {"home": str(home), "workspace": str(workspace), "root": root_id, "child": child_id}
    environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "--compressed-child-worker", json.dumps(configuration),
        cwd=workspace, env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 20)
        assert process.returncode == 0, (stdout.decode(), stderr.decode())
        replay = json.loads(stdout)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert replay["requests_before_send"] == 0
    cold_requests = [request for request in replay["requests"] if request["session_id"] == child_id]
    assert len(cold_requests) == 1
    replayed = cold_requests[0]
    assert replayed["turn_id"] != continued["turn_id"]
    assert replayed["messages"][:len(continued["messages"])] == continued["messages"]
    assert all(value in helpers.text(replayed) for value in (SUMMARY, LATEST, FOLLOWUP, FOLLOWUP_ANSWER, COLD))
    assert helpers.PRIVATE_ROOT not in helpers.text(replayed)
    assert_pairing(replayed, "read-retained-035", "image-retained-035")
    assert images(replayed) == [compaction.PNG_B]
    current = replay["child_events"]
    assert current[:len(events)] == events
    assert len(helpers.selected(current, "subagent/descriptor")) == 1
    activations = helpers.selected(current, "activation_created")
    assert len(activations) == len({helpers.run_id(event) for event in activations}) == 4
    for activation in activations:
        assert len([event for event in helpers.selected(current, "activation_finished")
                    if helpers.run_id(event) == helpers.run_id(activation)]) == 1
    for call_id in ("read-original-035", "image-original-035", "read-retained-035", "image-retained-035"):
        assert len([event for event in helpers.selected(current, "tool_result") if event.get("call_id") == call_id]) == 1
    for data in (compaction.PNG_A, compaction.PNG_B):
        digest = hashlib.sha256(data).hexdigest()
        asset = home / "projects" / project_id / "assets" / "sha256" / digest[:2] / digest
        assert asset.read_bytes() == data
        assert base64.b64encode(data).decode() not in json.dumps(current, ensure_ascii=False)


async def compressed_child_worker(configuration):
    """另一个解释器只显式恢复根，收到公开发信后才触发原子。"""
    requests = []

    async def model(request):
        requests.append(deepcopy(request))
        yield "冷重放核验完成" if request["session_id"] == configuration["child"] else "父已接纳冷恢复完成通知"

    async with open_application(ApplicationSpec(project_home=Path(configuration["home"]),
        workspace=Path(configuration["workspace"]), max_context=16384, model_transport=model)) as app:
        await app.invoke("resume_session", {"session_id": configuration["root"]})
        count = len(requests)
        receipt = await app.invoke("send_message", {"session_id": configuration["root"],
            "agent": "worker", "message": COLD})
        assert set(receipt) == {"messageId"} and receipt["messageId"]
        await helpers.wait_tree(app, configuration["root"])
        print(json.dumps({"requests_before_send": count, "requests": requests,
            "child_events": await helpers.facts(app, configuration["child"])}, ensure_ascii=False), flush=True)


@bounded
async def test_ac_sa_036(project):
    """真实安装CLI同请求两次activation，子给lead送信并公开完整来源而不泄密。"""
    home, workspace = project
    image = workspace / "cli-private.png"
    image.write_bytes(compaction.PNG_A)
    token = "continuable-cli-secret-token-036"
    provider_secret = "continuable-private-encrypted-reasoning-036"
    prompt = "根CLI单次请求036"
    child_prompt = "独立子CLI任务036"
    child_first = "子首轮完成原文036"
    continuation = "继续原子第二次activation036"
    direct_report = "子直接发送lead的唯一正文036"
    child_closing = "直接回报后不应重复的closing正文036"
    final_answer = "根CLI唯一最终答案036"
    overflowed = False
    sent_continue = False
    child_calls, root_calls, auxiliary = [], [], []

    async def respond(payload, writer, reader):
        nonlocal overflowed, sent_continue
        assert not {"purpose", "compaction_id", "max_context", "max_output"}.intersection(payload)
        if compaction.is_auxiliary(payload):
            auxiliary.append(deepcopy(payload))
            assert payload["max_output_tokens"] == 2048 and not payload.get("tools")
            await compaction.sse(writer, compaction.completed("CLI子摘要：首轮核验已结束，继续当前任务"))
            return
        assert "max_output_tokens" not in payload
        body = compaction.content_text(payload)
        outputs = [item for item in payload["input"] if item.get("type") == "function_call_output"]
        by_id = {item["call_id"]: json.loads(item["output"]) for item in outputs}
        if child_prompt in body and prompt not in body:
            child_calls.append(deepcopy(payload))
            if continuation not in body:
                if "cli-child-read-036" not in by_id:
                    packet = compaction.tool_completed("cli-child-read-036", "read_file", {"name": "visible.txt"})
                    packet["response"]["output"].insert(0, {"type": "reasoning", "id": "child-private-036",
                        "summary": [], "encrypted_content": provider_secret})
                    await compaction.sse(writer, packet)
                else:
                    assert provider_secret in json.dumps(payload, ensure_ascii=False)
                    await compaction.sse(writer, compaction.completed(child_first))
                return
            if not overflowed:
                overflowed = True
                await compaction.http_failure(writer)
                return
            if "cli-child-to-lead-036" not in by_id:
                await compaction.sse(writer, compaction.tool_completed("cli-child-to-lead-036", "send_message",
                    {"agent": "lead", "message": direct_report}))
            else:
                assert set(by_id["cli-child-to-lead-036"]["value"]) == {"messageId"}
                await compaction.sse(writer, compaction.completed(child_closing))
            return
        if continuation in body and prompt not in body:
            child_calls.append(deepcopy(payload))
            if "cli-child-to-lead-036" not in by_id:
                await compaction.sse(writer, compaction.tool_completed("cli-child-to-lead-036", "send_message",
                    {"agent": "lead", "message": direct_report}))
            else:
                assert set(by_id["cli-child-to-lead-036"]["value"]) == {"messageId"}
                await compaction.sse(writer, compaction.completed(child_closing))
            return
        root_calls.append(deepcopy(payload))
        assert prompt in body
        if "cli-spawn-036" not in by_id:
            assert compaction.wire_images(payload) == [compaction.PNG_A]
            await compaction.sse(writer, compaction.tool_completed("cli-spawn-036", "subagent", {
                "description": "同子两次activation核验", "prompt": child_prompt, "name": "cli-worker"}))
        elif child_first in body and not sent_continue:
            sent_continue = True
            assert by_id["cli-spawn-036"] == {"state": "succeeded", "value": {"kind": "activation", "name": "cli-worker"}}
            await compaction.sse(writer, compaction.tool_completed("cli-continue-036", "send_message",
                {"agent": "cli-worker", "message": continuation}))
        elif direct_report in body:
            assert set(by_id["cli-continue-036"]["value"]) == {"messageId"}
            await compaction.sse(writer, compaction.completed(final_answer))
        else:
            await compaction.sse(writer, compaction.completed("父首轮结束，等待子核验036"))

    executable = Path(os.environ.get("DSH_LUA_EXECUTABLE", str(Path(sys.executable).with_name("dsh-lua"))))
    assert executable.is_file(), "必须运行已安装命令"
    excluded = {"DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_MAX_STEPS", "DSH_LUA_HOME",
                "DSH_MAX_PARALLEL_TOOL_CALLS", "PYTHONPATH", "PYTHONHOME"}
    environment = {key: value for key, value in os.environ.items() if key not in excluded}
    async with compaction.gateway(respond) as (endpoint, payloads):
        environment.update(DSH_LUA_HOME=str(home), DSH_BASE_URL=endpoint.removesuffix("/v1/responses"),
                           DSH_API_KEY=token, MODEL="continuable-cli-loopback[16384]", EFFORT="high")
        process = await asyncio.create_subprocess_exec(str(executable), "run", "--workspace", str(workspace),
            "--format", "jsonl", "--image", str(image), "--", prompt, cwd=workspace, env=environment,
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
    assert frames[-1]["state"] == "succeeded" and frames[-1]["text"] == final_answer
    events = [frame["event"] for frame in frames if frame["kind"] == "event"]
    root_id = frames[0]["session_id"]
    created = helpers.selected(events, "activation_created")
    assert len(created) == 2 and len({helpers.run_id(event) for event in created}) == 2
    child_ids = {event.get("child_session_id") or event["session_id"] for event in created}
    assert len(child_ids) == 1
    child_id = child_ids.pop()
    assert child_id != root_id
    for activation in created:
        assert len([event for event in helpers.selected(events, "activation_finished")
                    if helpers.run_id(event) == helpers.run_id(activation)]) == 1
    results = {event["call_id"]: event for event in helpers.selected(events, "tool_result")}
    assert results["cli-spawn-036"]["result"]["value"] == {"kind": "activation", "name": "cli-worker"}
    receipt = results["cli-continue-036"]["result"]["value"]
    assert set(receipt) == {"messageId"}
    agent_messages = [event for event in helpers.selected(events, "inbox_pending")
                      if event.get("source", {}).get("kind") == "agent-message"]
    delivered = next(event for event in agent_messages if event["source"]["message_id"] == receipt["messageId"])
    assert delivered["source"]["sender_session_id"] == root_id
    assert delivered["source"]["target_session_id"] == child_id
    report_receipt = results["cli-child-to-lead-036"]["result"]["value"]
    report = next(event for event in agent_messages if event["source"]["message_id"] == report_receipt["messageId"])
    assert report["source"]["sender_session_id"] == child_id
    assert report["source"]["target_session_id"] == root_id
    notices = [event for event in helpers.selected(events, "inbox_pending")
               if event.get("source", {}).get("kind") == "subagent"]
    assert len(notices) == 2 and child_closing not in notices[-1].get("text", "")
    assert child_closing not in compaction.content_text(root_calls[-1])
    root_inputs = [event for event in helpers.selected(events, "model_input") if event["session_id"] == root_id]
    assert len({event["turn_id"] for event in root_inputs}) >= 2
    assert any(message.get("source", {}).get("message_id") == report_receipt["messageId"]
               for event in root_inputs for message in event["messages"])
    assert all(not compaction.wire_images(payload) for payload in child_calls)
    assert auxiliary and overflowed and sent_continue
    assert len(helpers.selected(events, "compaction/start")) == 1
    assert len(helpers.selected(events, "compaction/replace")) == 1
    inputs = helpers.selected(events, "model_input")
    assert all(event.get("purpose") in {"conversation", "compaction"} for event in inputs)
    assert len([event for event in inputs if event.get("purpose") == "compaction"]) == len(auxiliary)
    public = stdout + stderr
    for secret in (token.encode(), provider_secret.encode(), base64.b64encode(compaction.PNG_A), b"_private", b"provider_items"):
        assert secret not in public
    assert provider_secret in compaction.encoded(payloads), "必须真实重放私有provider材料后检查公开脱敏"


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--compressed-child-worker":
    asyncio.run(compressed_child_worker(json.loads(sys.argv[2])))
