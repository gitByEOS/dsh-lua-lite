"""安装版压缩验收：真实回环网关、消息投影和持久故障边界。"""

import asyncio
import base64
from contextlib import asynccontextmanager
from copy import deepcopy
from functools import wraps
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sqlite3
import os
import signal
import sys
import threading

import pytest


MODEL = "compaction-loopback"
TOKEN = "compaction-test-private-token"
SUMMARY = "已完成旧资料核验，继续遵守用户约束并处理当前问题"
CURRENT = "保留当前原句：不要覆盖已完成文件，继续核验剩余结果"
OLD = "旧目标：保留路径 src/example.lua、错误 E42 和未完成核验\n" + "历史资料甲乙丙丁0123456789\n" * 200
PNG_A = b"\x89PNG\r\n\x1a\nfirst-compaction-image-IEND\xaeB`\x82"
PNG_B = b"\x89PNG\r\n\x1a\nother-compaction-image-IEND\xaeB`\x82"


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 45))
    return run


@pytest.fixture(autouse=True)
def installed_wheel():
    import dsh_lua

    source = Path(dsh_lua.__file__).resolve()
    distribution = importlib.metadata.distribution("dsh-lua")
    assert "site-packages" in source.parts, f"必须使用已安装wheel：{source}"
    direct = distribution.read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable"), "禁止editable安装"


@pytest.fixture
def project(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "visible.txt").write_text("真实工具结果：不许重复执行", encoding="utf-8")
    return tmp_path / "home", workspace


async def reached(event):
    await asyncio.wait_for(event.wait(), 8)


def selected(events, kind):
    return [event for event in events if event["kind"] == kind]


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def is_auxiliary(payload):
    return "max_output_tokens" in payload


def content_text(payload):
    texts = []
    for item in payload["input"]:
        content = item.get("content")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts.extend(part["text"] for part in content if part.get("type") == "input_text")
    return "\n".join(texts)


def completed(text):
    return {"type": "response.completed", "response": {"status": "completed", "output": [
        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}]}}


def tool_completed(call_id, name="read_file", arguments=None):
    return {"type": "response.completed", "response": {"status": "completed", "output": [
        {"type": "function_call", "call_id": call_id, "name": name,
         "arguments": json.dumps(arguments or {"name": "visible.txt"}, ensure_ascii=False)}]}}


async def sse(writer, *packets):
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
    for packet in packets:
        writer.write(b"data: " + json.dumps(packet, ensure_ascii=False).encode() + b"\r\n\r\n")
    await writer.drain()


async def http_failure(writer, status=400, code="context_length_exceeded", field="code"):
    body = json.dumps({"error": {field: code, "message": TOKEN}}, ensure_ascii=False).encode()
    writer.write(f"HTTP/1.1 {status} Error\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    await writer.drain()


@asynccontextmanager
async def gateway(respond):
    """每条连接绑定自身请求，屏障不依赖共享末项或固定休眠。"""
    requests, errors, handlers = [], [], set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode().splitlines()
            if headers[0] == "GET /api/tags HTTP/1.1":
                body = json.dumps({"models": [{"name": name} for name in (
                    "回环模型", "回环调试模型", "回环团队模型", "cache-usage-loopback")]}).encode()
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
                await writer.drain()
                return
            assert headers[0] == "POST /v1/responses HTTP/1.1"
            length = next(int(line.split(":", 1)[1]) for line in headers if line.lower().startswith("content-length:"))
            request = json.loads(await reader.readexactly(length))
            assert not {"purpose", "compaction_id", "max_context"}.intersection(request), "内部元数据不能进入网关本体"
            requests.append(request)
            await respond(request, writer, reader)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as issue:
            errors.append(issue)
        finally:
            handlers.discard(task)
            writer.close()
            try:
                await writer.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        try:
            yield f"http://127.0.0.1:{port}/v1/responses", requests
        finally:
            active = tuple(handlers)
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
    assert not errors, errors


@asynccontextmanager
async def application(project, respond, **options):
    import httpx
    from dsh_lua import ApplicationSpec, open_application
    from dsh_lua.host.model_http import make_transport

    home, workspace = project
    async with gateway(respond) as (endpoint, payloads), httpx.AsyncClient(trust_env=False, timeout=20) as client:
        actual = make_transport(client, endpoint, MODEL, TOKEN, effort="high")
        requests, closed = [], []

        async def transport(request):
            index = len(requests)
            requests.append(deepcopy(request))
            try:
                async for item in actual(request):
                    yield item
            finally:
                closed.append(index)

        transport.request_options = actual.request_options
        spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=transport,
                               **({"max_context": 16384} | options))
        async with open_application(spec) as app:
            yield app, requests, payloads, closed


async def turn(app, prompt=CURRENT, session=None, images=()):
    from dsh_lua import RunInput

    handle = await app.start_turn(RunInput(prompt, session_id=session, images=images))
    result = await handle.result()
    frames = [frame async for frame in handle.frames()]
    return handle, result, frames


async def seed(app, texts=(OLD, "第二轮旧输入：接着保存上下文")):
    session = None
    for text in texts:
        handle, result, _ = await turn(app, text, session)
        assert result["state"] == "succeeded", result
        session = handle.session_id
    return session


async def events(app, session):
    info = await app.invoke("project_info", {})
    result, cursor = [], 0
    while True:
        page = await app.invoke("read_events", {"project_id": info["project_id"], "session_id": session,
                                                "after_seq": cursor, "limit": 7})
        if not page["events"]:
            return result
        result.extend(page["events"])
        cursor = page["next_after_seq"]
        assert cursor == result[-1]["seq"]


async def history(home, operation, payload):
    from dsh_lua import ApplicationSpec, open_application

    async with open_application(ApplicationSpec(project_home=home, profile="history")) as app:
        return await app.invoke(operation, payload)


def assert_successful_switch(facts, request):
    starts = selected(facts, "compaction/start")
    summaries = selected(facts, "compaction/summary")
    replacements = selected(facts, "compaction/replace")
    ends = selected(facts, "compaction/end")
    assert len(starts) == len(summaries) == len(replacements) == len(ends) == 1
    assert ends[0]["state"] == "succeeded"
    start, summary, replacement = starts[0], summaries[0], replacements[0]
    assert replacement["summary_seq"] == summary["seq"]
    assert start["compaction_id"] == summary["compaction_id"] == replacement["compaction_id"] == ends[0]["compaction_id"]
    assert summary["shadowed_seqs"] == replacement["shadowed_seqs"] == start["shadowed_seqs"]
    assert set(start["shadowed_seqs"]).isdisjoint(start["retained_seqs"])
    assert set(start["surface_seqs"]) == set(start["shadowed_seqs"]) | set(start["retained_seqs"])
    checkpoint = next(message for message in request["messages"] if message.get("text") == summary["text"])
    assert checkpoint["role"] == "user" and SUMMARY in checkpoint["text"]
    assert not any(OLD in message.get("text", "") for message in request["messages"])
    assert request["messages"][-1] == {"role": "user", "text": CURRENT}
    assert all(not key.startswith("_") for message in request["messages"] for key in message)
    return summary


def assert_auxiliary_records(facts, requests):
    inputs, outputs = selected(facts, "model_input"), selected(facts, "model_output")
    auxiliary = [request for request in requests if request.get("purpose") == "compaction"]
    assert auxiliary
    assert all(request.get("purpose") in {"conversation", "compaction"} for request in requests)
    assert all(request["max_output_tokens"] == 2048 for request in auxiliary)
    assert all(not request.get("tools") for request in auxiliary)
    assert len([event for event in inputs if event.get("purpose") == "compaction"]) == len(auxiliary)
    assert len([event for event in outputs if event.get("purpose") == "compaction"]) == len(auxiliary)
    ids = {request["compaction_id"] for request in auxiliary}
    assert len(ids) == 1
    assert all(event.get("compaction_id") in ids for event in inputs + outputs if event.get("purpose") == "compaction")


class RecoveryGateway:
    """种子轮次正常，仅对含当前输入的普通请求报一次超限。"""

    def __init__(self, *, summary=SUMMARY, retry_failure=False, answer="压缩后继续成功"):
        self.summary, self.answer = summary, answer
        self.retry_failure = retry_failure
        self.failed, self.retries = False, 0

    async def __call__(self, payload, writer, reader):
        if is_auxiliary(payload):
            await sse(writer, completed(self.summary))
        elif CURRENT not in content_text(payload):
            await sse(writer, completed("种子轮次已完成"))
        elif not self.failed:
            self.failed = True
            await http_failure(writer)
        else:
            self.retries += 1
            if self.retry_failure:
                await http_failure(writer)
            else:
                await sse(writer, completed(self.answer))


@bounded
async def test_ac_cp_001(project):
    scenario = RecoveryGateway()
    async with application(project, scenario) as (app, requests, payloads, closed):
        session = await seed(app)
        handle, result, frames = await turn(app, session=session)
        assert result["state"] == "succeeded", result
        facts = await events(app, session)
        ordinary = [request for request in requests if request.get("purpose") == "conversation"]
        summary = assert_successful_switch(facts, ordinary[-1])
        assert len(encoded(ordinary[-1]["messages"]).encode()) < len(encoded(ordinary[-2]["messages"]).encode())
        assert ordinary[-1]["session_id"] == ordinary[-2]["session_id"] == session
        assert ordinary[-1]["turn_id"] == ordinary[-2]["turn_id"] == handle.turn_id
        assert scenario.retries == 1
        assert len(selected([event for event in facts if event.get("turn_id") == handle.turn_id], "step_start")) == 1
        assert_auxiliary_records(facts, requests)
        assert len(closed) == len(requests) == len(payloads)
        assert not any(SUMMARY in frame.get("text", "") for frame in frames if frame["kind"] in {"preview", "assistant"})
        assert summary["text"] != result["text"]


CONFIRMED = [("http", status, field, code) for status in (400, 413, 422)
             for field, code in (("code", "context_length_exceeded"), ("type", "context_window_exceeded"))]
CONFIRMED += [(kind, 200, "code", "context_length_exceeded") for kind in
              ("response.failed", "response.incomplete", "error")]
UNCONFIRMED = [("http", status, "code", code) for status, code in
               ((413, None), (400, "invalid_request_error"), (401, "context_length_exceeded"),
                (429, "context_length_exceeded"), (500, "context_length_exceeded"))]
UNCONFIRMED += [("response.incomplete", 200, "code", None), ("disconnect", 0, "code", None)]


@pytest.mark.parametrize("kind,status,field,code", CONFIRMED + UNCONFIRMED)
@bounded
async def test_ac_cp_002(project, kind, status, field, code):
    confirmed = (kind, status, field, code) in CONFIRMED
    failed, auxiliary = False, []

    async def respond(payload, writer, reader):
        nonlocal failed
        if is_auxiliary(payload):
            auxiliary.append(payload)
            await sse(writer, completed(SUMMARY))
        elif CURRENT not in content_text(payload) or failed:
            await sse(writer, completed("正常答复"))
        else:
            failed = True
            if kind == "http":
                await http_failure(writer, status, code, field)
            elif kind != "disconnect":
                error = {field: code, "message": TOKEN}
                packet = {"type": kind, "error": error} if kind == "error" else {
                    "type": kind, "response": {"status": kind.rsplit(".", 1)[-1], "error": error}}
                await sse(writer, packet)

    async with application(project, respond) as (app, requests, payloads, closed):
        session = await seed(app)
        _, result, frames = await turn(app, session=session)
        facts = await events(app, session)
        assert result["state"] == ("succeeded" if confirmed else "failed"), result
        assert bool(selected(facts, "compaction/start")) == confirmed
        assert bool(auxiliary) == confirmed
        if confirmed:
            failures = [event for event in selected(facts, "model_output") if event.get("purpose") == "conversation"]
            assert any(event.get("code") == "context_window_exceeded" for event in failures)
        assert TOKEN not in encoded(facts + frames)
        assert len(closed) == len(requests) == len(payloads)


@bounded
async def test_ac_cp_003(project):
    """最近工具整批保留，旧完整交换被遮蔽，不留下孤立结果。"""
    calls, failed = 0, False

    async def respond(payload, writer, reader):
        nonlocal calls, failed
        if is_auxiliary(payload):
            await sse(writer, completed(SUMMARY))
        elif CURRENT not in content_text(payload):
            await sse(writer, completed("旧助手正文"))
        elif not failed:
            calls += 1
            if calls <= 2:
                await sse(writer, tool_completed("older-exchange" if calls == 1 else "retained-exchange"))
            else:
                failed = True
                await http_failure(writer)
        else:
            await sse(writer, completed("保留工具交换后成功"))

    async with application(project, respond) as (app, requests, payloads, closed):
        session = await seed(app)
        _, result, _ = await turn(app, session=session)
        assert result["state"] == "succeeded", result
        facts = await events(app, session)
        ordinary = [request for request in requests if request.get("purpose") == "conversation"]
        before, after = ordinary[-2]["messages"], ordinary[-1]["messages"]
        retained = [message for message in before if message.get("tool_call_id") == "retained-exchange"
                    or any(call["id"] == "retained-exchange" for call in message.get("tool_calls", []))]
        assert len(retained) == 2
        assert [message for message in after if message in retained] == retained
        assert not any(message.get("tool_call_id") == "older-exchange" or
                       any(call["id"] == "older-exchange" for call in message.get("tool_calls", [])) for message in after)
        current = {"role": "user", "text": CURRENT}
        assert before.count(current) == after.count(current) == 1
        assert after.index(current) < after.index(retained[0]) < after.index(retained[1])
        starts, batches = selected(facts, "compaction/start"), selected(facts, "message_batch")
        assert len(starts) == 1 and len(batches) == 2
        assert batches[0]["seq"] in starts[0]["shadowed_seqs"]
        assert batches[1]["seq"] in starts[0]["retained_seqs"]
        retry_calls = [item["call_id"] for item in payloads[-1]["input"] if item.get("type") == "function_call"]
        retry_results = [item["call_id"] for item in payloads[-1]["input"] if item.get("type") == "function_call_output"]
        assert retry_calls == retry_results == ["retained-exchange"]
        assert len(closed) == len(requests)


@bounded
async def test_ac_cp_004(project):
    """网关按实际字节拒绝大块，成功块无重叠无遗漏。"""
    markers = [f"材料-{index:04d}-甲乙丙丁\n" for index in range(2400)]
    material = "".join(markers)
    accepted, rejected, summaries = [], [], []
    failed = False

    async def respond(payload, writer, reader):
        nonlocal failed
        if is_auxiliary(payload):
            text = payload["input"][-1]["content"]
            assert isinstance(text, str)
            context = payload["input"][-2]["content"]
            source = json.loads(context.split("\n当前资料来源：", 1)[1])
            assert source["role"] in {"user", "assistant"}
            assert isinstance(source["source_seq"], int) and source["message_index"] == 1
            if len(text.encode()) > 6000:
                rejected.append(text)
                await http_failure(writer, 413)
            else:
                accepted.append(text)
                summaries.append(f"已压缩{len(accepted)}块；" + SUMMARY)
                if len(accepted) > 1:
                    assert summaries[-2] in content_text(payload)
                await sse(writer, completed(summaries[-1]))
        elif CURRENT not in content_text(payload):
            await sse(writer, completed("历史已读"))
        elif not failed:
            failed = True
            await http_failure(writer)
        else:
            await sse(writer, completed("所有资料均已消费"))

    async with application(project, respond, max_context=8192) as (app, requests, payloads, closed):
        session = await seed(app, (material, "最新旧轮输入"))
        _, result, frames = await turn(app, session=session)
        assert result["state"] == "succeeded", result
        assert rejected and len(accepted) > 3
        joined = "".join(text.removeprefix("接续历史资料：\n") for text in accepted)
        identifiers = [marker.rstrip("\n") for marker in markers]
        positions = [joined.index(marker) for marker in identifiers]
        assert positions == sorted(positions)
        assert all(joined.count(marker) == 1 for marker in identifiers)
        auxiliary = [request for request in requests if request.get("purpose") == "compaction"]
        assert len(auxiliary) == len(accepted) + len(rejected) <= 64
        assert all(request["max_output_tokens"] == 1024 for request in auxiliary)
        assert all(payload["max_output_tokens"] == 1024 for payload in payloads if is_auxiliary(payload))
        assert all(payload["model"] == MODEL and payload["reasoning"]["effort"] == "high" for payload in payloads)
        assert not any("已压缩" in frame.get("text", "") for frame in frames if frame["kind"] in {"assistant", "preview"})
        assert len(closed) == len(requests)


@pytest.mark.parametrize("output", ["blank", "unicode_blank", "tool_calls", "incomplete", "oversized", "not_shorter", "unfit", "limit"])
@bounded
async def test_ac_cp_005(project, output):
    scenario, auxiliary = RecoveryGateway(), []

    async def respond(payload, writer, reader):
        if not is_auxiliary(payload):
            return await scenario(payload, writer, reader)
        auxiliary.append(payload)
        if output == "tool_calls":
            await sse(writer, tool_completed("forbidden-summary-tool", "create_file", {"name": "forbidden.txt", "text": "不得执行"}))
        elif output == "incomplete":
            await sse(writer, {"type": "response.output_text.delta", "delta": "部分摘要"},
                      {"type": "response.incomplete", "response": {"status": "incomplete"}})
        elif output == "unfit":
            await http_failure(writer)
        elif output == "limit":
            await sse(writer, completed(SUMMARY))
        else:
            text = {"blank": " \n\t", "unicode_blank": "　   ", "oversized": "甲" * 3000,
                    "not_shorter": "甲" * 2700}[output]
            await sse(writer, completed(text))

    texts = ("短旧输入", "旧轮结束") if output == "not_shorter" else (OLD, "旧轮结束")
    if output == "limit":
        texts = tuple(f"旧资料{index}：" + "历史正文" * 20 for index in range(40))
    async with application(project, respond, permission_mode="workspace-write") as (app, requests, payloads, closed):
        session = await seed(app, texts)
        _, result, _ = await turn(app, session=session)
        assert result["state"] == "failed", result
        assert result["code"] == "context_window_exceeded"
        facts = await events(app, session)
        assert len(selected(facts, "compaction/start")) == len(selected(facts, "compaction/end")) == 1
        end = selected(facts, "compaction/end")[0]
        assert end["state"] == "failed"
        if output == "limit":
            assert len(auxiliary) == 64 and end["code"] == "compaction_request_limit"
        assert not selected(facts, "compaction/replace") and not selected(facts, "compaction/summary")
        assert 1 <= len(auxiliary) <= 64 and scenario.retries == 0
        assert not selected(facts, "tool_result") and not (project[1] / "forbidden.txt").exists()
        assert len(closed) == len(requests) == len(payloads)
    if output == "tool_calls":
        async with application(project, RecoveryGateway()) as (app, requests, _, _):
            await app.invoke("resume_session", {"session_id": session})
            assert not requests, "恢复不能执行拒绝的辅助工具调用"
            assert not selected(await events(app, session), "tool_result")
        assert not (project[1] / "forbidden.txt").exists()


@bounded
async def test_ac_cp_006(project):
    """两次替换后冷打开仍使用最新检查点，原日志与导出不丢历史。"""
    scenario = RecoveryGateway(answer="已完成" + OLD)
    async with application(project, scenario) as (app, requests, _, _):
        session = await seed(app)
        _, result, _ = await turn(app, session=session)
        assert result["state"] == "succeeded", result
        scenario.failed = False
        scenario.summary = SUMMARY + "；第二次合并"
        _, result, _ = await turn(app, session=session)
        assert result["state"] == "succeeded", result
        facts = await events(app, session)
        summaries, replacements = selected(facts, "compaction/summary"), selected(facts, "compaction/replace")
        assert len(summaries) == len(replacements) == 2
        assert replacements[0]["seq"] in replacements[1]["shadowed_seqs"]
        info = await app.invoke("project_info", {})
        latest = next(request for request in reversed(requests) if request.get("purpose") == "conversation")
    followup = RecoveryGateway()
    followup.failed = True
    async with gateway(followup) as (endpoint, _):
        configuration = {"phase": "replay", "home": str(project[0]), "workspace": str(project[1]),
                         "endpoint": endpoint, "session_id": session}
        environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
        process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
            "--compaction-worker", json.dumps(configuration), cwd=project[1], env=environment,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            replayed = await process_message(process)
            assert await asyncio.wait_for(process.wait(), 8) == 0, (await process.stderr.read()).decode()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    assert replayed["kind"] == "replayed" and replayed["result"]["state"] == "succeeded"
    requests = replayed["requests"]
    assert requests[0]["messages"][:-2] == latest["messages"]
    assert requests[0]["messages"][-2]["text"] == "已完成" + OLD
    assert requests[0]["messages"][-1] == {"role": "user", "text": "冷打开后的新输入"}
    after = (await history(project[0], "read_session", {"project_id": info["project_id"], "session_id": session}))["events"]
    assert after[:len(facts)] == facts
    exported = await history(project[0], "export_transcript", {"project_id": info["project_id"],
        "root_session_id": session, "max_bytes": 5_000_000})
    rows = [json.loads(line) for path in Path(exported["path"]).rglob("*.jsonl") for line in path.read_text().splitlines()]
    public_rows = [{key: value for key, value in event.items() if key not in {"_private", "event_key"}} for event in rows]
    assert all(event in public_rows for event in facts)
    assert any(event.get("text") == OLD for event in rows if event["kind"] == "input")
    assert all(summary in public_rows for summary in summaries)


async def process_message(process):
    raw = await asyncio.wait_for(process.stdout.readline(), 12)
    if not raw:
        raise AssertionError("压缩子进程提前结束：" + (await process.stderr.read()).decode())
    return json.loads(raw)


@pytest.mark.parametrize("phase", ["start", "before", "after", "corrupt"])
@bounded
async def test_ac_cp_007(project, phase):
    """三个耐久屏障强杀，独立只读观察旧表面或完整成功批次。"""
    from dsh_lua import ApplicationError

    configuration = {"home": str(project[0]), "workspace": str(project[1]),
                     "phase": "after" if phase == "corrupt" else phase}
    scenario = RecoveryGateway()
    async with gateway(scenario) as (endpoint, payloads):
        configuration["endpoint"] = endpoint
        environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
        process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
            "--compaction-worker", json.dumps(configuration), cwd=project[1], env=environment,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            ready = await process_message(process)
            assert ready["kind"] == "ready", ready
            marker = await process_message(process)
            assert marker == {"kind": "barrier", "phase": configuration["phase"]}, marker
            query = {"project_id": ready["project_id"], "session_id": ready["session_id"]}
            before = (await history(project[0], "read_session", query))["events"]
            other_query = {"project_id": ready["project_id"], "session_id": ready["other_session_id"]}
            unrelated = (await history(project[0], "read_session", other_query))["events"]
            assert len(selected(before, "compaction/start")) == 1
            assert len(selected(before, "compaction/replace")) == (1 if phase in {"after", "corrupt"} else 0)
            assert len(selected(before, "compaction/summary")) == len(selected(before, "compaction/replace"))
            assert len(selected(before, "compaction/end")) == len(selected(before, "compaction/replace"))
            assert (await history(project[0], "read_session", query))["events"] == before
            process.kill()
            assert await asyncio.wait_for(process.wait(), 5) == -signal.SIGKILL
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        count = len(payloads)
        if phase == "corrupt":
            database = project[0] / "projects" / ready["project_id"] / "state.sqlite3"
            with sqlite3.connect(database) as connection:
                end = selected(before, "compaction/end")[0]
                connection.execute("DELETE FROM events WHERE event_id=?", (end["event_id"],))
            async with application(project, RecoveryGateway()) as (app, requests, _, _):
                with pytest.raises(ApplicationError):
                    await app.invoke("resume_session", {"session_id": ready["session_id"]})
                assert not requests
            return
        async with application(project, RecoveryGateway()) as (app, requests, _, _):
            await app.invoke("resume_session", {"session_id": ready["session_id"]})
            repaired = await events(app, ready["session_id"])
            ends = selected(repaired, "compaction/end")
            assert len(ends) == 1 and ends[0]["state"] == ("succeeded" if phase == "after" else "interrupted")
            assert selected(repaired, "compaction/replace") == selected(before, "compaction/replace")
            await app.invoke("resume_session", {"session_id": ready["session_id"]})
            assert await events(app, ready["session_id"]) == repaired
            assert not requests and len(payloads) == count, "恢复不能自动外发模型"
        assert (await history(project[0], "read_session", other_query))["events"] == unrelated


async def compaction_worker(configuration):
    """独立进程只注入现有存储原语，不增加产品入口。"""
    if configuration["phase"] == "replay":
        await replay_worker(configuration)
        return
    import httpx
    from dsh_lua import ApplicationSpec, RunInput, open_application
    from dsh_lua.host.model_http import make_transport
    from dsh_lua.host.project_store import ProjectStore

    armed = False
    original_insert, original_batch = ProjectStore._insert_event, ProjectStore._append_batch
    blocked = threading.Event()

    def stop(phase):
        print(json.dumps({"kind": "barrier", "phase": phase}), flush=True)
        blocked.wait()

    def insert(self, event):
        result = original_insert(self, event)
        if armed and configuration["phase"] == "before" and event["kind"] == "compaction/replace":
            stop("before")
        return result

    def append(self, headers, batch):
        result = original_batch(self, headers, batch)
        kinds = {event["kind"] for event in batch}
        if armed and configuration["phase"] == "start" and "compaction/start" in kinds:
            stop("start")
        if armed and configuration["phase"] == "after" and "compaction/replace" in kinds:
            stop("after")
        return result

    ProjectStore._insert_event, ProjectStore._append_batch = insert, append
    async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
        transport = make_transport(client, configuration["endpoint"], MODEL, TOKEN, effort="high")
        spec = ApplicationSpec(project_home=Path(configuration["home"]), workspace=Path(configuration["workspace"]),
                               model_transport=transport, max_context=16384)
        async with open_application(spec) as app:
            session = await seed(app)
            other, result, _ = await turn(app, "不属于所选恢复树的独立根")
            assert result["state"] == "succeeded"
            info = await app.invoke("project_info", {})
            print(json.dumps({"kind": "ready", "project_id": info["project_id"], "session_id": session,
                              "other_session_id": other.session_id}), flush=True)
            armed = True
            handle = await app.start_turn(RunInput(CURRENT, session_id=session))
            await handle.result()
            raise AssertionError("未到达指定压缩存储屏障")


async def replay_worker(configuration):
    import httpx
    from dsh_lua import ApplicationSpec, open_application
    from dsh_lua.host.model_http import make_transport

    async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
        actual = make_transport(client, configuration["endpoint"], MODEL, TOKEN, effort="high")
        requests = []

        async def transport(request):
            requests.append(deepcopy(request))
            async for item in actual(request):
                yield item

        transport.request_options = actual.request_options
        spec = ApplicationSpec(project_home=Path(configuration["home"]), workspace=Path(configuration["workspace"]),
                               model_transport=transport, max_context=16384)
        async with open_application(spec) as app:
            _, result, _ = await turn(app, "冷打开后的新输入", configuration["session_id"])
        print(json.dumps({"kind": "replayed", "requests": requests, "result": result}, ensure_ascii=False), flush=True)


@bounded
async def test_ac_cp_008(project):
    """摘要流挂起时取消，不得把迟到摘要变成替换或重试。"""
    entered, disconnected = asyncio.Event(), asyncio.Event()
    scenario = RecoveryGateway()

    async def respond(payload, writer, reader):
        if not is_auxiliary(payload):
            return await scenario(payload, writer, reader)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
        await writer.drain()
        entered.set()
        try:
            await reader.read()
        except ConnectionResetError:
            pass
        disconnected.set()

    from dsh_lua import RunInput

    async with application(project, respond, max_parallel_model_calls=1) as (app, requests, _, closed):
        session = await seed(app)
        handle = await app.start_turn(RunInput(CURRENT, session_id=session))
        await reached(entered)
        await app.invoke("interrupt_agent", {"session_id": session})
        result = await handle.result()
        await reached(disconnected)
        assert result["state"] == "cancelled", result
        facts = await events(app, session)
        assert not selected(facts, "compaction/replace")
        assert selected(facts, "compaction/end")[-1]["state"] == "cancelled"
        count = len(requests)
        _, next_result, _ = await turn(app, "验证取消后模型供给可复用")
        assert next_result["state"] == "succeeded" and len(requests) == count + 1
        assert scenario.retries == 0 and len(closed) == len(requests)


@pytest.mark.parametrize("boundary", ["start", "replace", "committed", "retry"])
@bounded
async def test_ac_cp_009(project, monkeypatch, boundary):
    """真实事务前失败与提交后未知均阻止普通重试。"""
    from dsh_lua import ApplicationError
    from dsh_lua.host.project_store import ProjectStore
    import dsh_lua.host.project_store as storage

    original_insert, original_sync = ProjectStore._insert_event, storage.sync_file
    armed, injected, observed = False, [], set()
    flushes = 0
    original_flush = ProjectStore.flush

    def insert(self, event):
        result = original_insert(self, event)
        if armed:
            observed.add(event["kind"])
            if boundary == "replace" and event["kind"] == "compaction/replace":
                injected.append("replace")
                raise sqlite3.OperationalError("压缩批次提交前失败")
        return result

    def sync(descriptor):
        if armed and not injected and ((boundary == "start" and "compaction/start" in observed)
                                      or (boundary == "committed" and "compaction/replace" in observed)):
            injected.append(boundary)
            raise OSError("压缩耐久同步失败")
        return original_sync(descriptor)

    async def flush(self):
        nonlocal flushes
        if armed and boundary == "retry" and "compaction/replace" in observed:
            flushes += 1
            if flushes == 1:
                injected.append("retry")
                raise ApplicationError("storage_error")
        return await original_flush(self)

    monkeypatch.setattr(ProjectStore, "_insert_event", insert)
    monkeypatch.setattr(storage, "sync_file", sync)
    monkeypatch.setattr(ProjectStore, "flush", flush)
    scenario = RecoveryGateway()
    session, project_id = None, None
    try:
        async with application(project, scenario) as (app, requests, _, _):
            session = await seed(app)
            project_id = (await app.invoke("project_info", {}))["project_id"]
            armed = True
            try:
                _, result, _ = await turn(app, session=session)
                assert result["state"] == "failed" and result["code"].startswith("storage"), result
            except ApplicationError as issue:
                assert issue.code.startswith("storage"), issue.code
            assert injected == [boundary]
            assert scenario.retries == 0
            count = len(requests)
            with pytest.raises(ApplicationError) as issue:
                await turn(app, "故障后不得继续模型", session)
            assert issue.value.code.startswith("storage")
            assert len(requests) == count
    except ApplicationError as issue:
        assert injected and issue.code.startswith("storage"), issue.code
    armed = False
    persisted = await history(project[0], "read_session", {"project_id": project_id, "session_id": session})
    facts = persisted["events"]
    replacements = selected(facts, "compaction/replace")
    assert len(replacements) == (1 if boundary in {"committed", "retry"} else 0)
    assert not [event for event in selected(facts, "compaction/end") if event["state"] == "failed"]
    async with application(project, RecoveryGateway()) as (app, requests, _, _):
        await app.invoke("resume_session", {"session_id": session})
        assert not requests
        repaired = await events(app, session)
        assert selected(repaired, "compaction/replace") == replacements
        assert len(selected(repaired, "compaction/end")) == 1


@bounded
async def test_ac_cp_010(project):
    """工具已完成后连续超限，只恢复同一步一次且不重做副作用。"""
    invocations, failures = 0, 0

    async def respond(payload, writer, reader):
        nonlocal invocations, failures
        if is_auxiliary(payload):
            await sse(writer, completed(SUMMARY))
        elif CURRENT not in content_text(payload):
            await sse(writer, completed("种子已完成"))
        elif not any(item.get("type") == "function_call_output" for item in payload["input"]):
            invocations += 1
            await sse(writer, tool_completed("unique-write", "create_file", {"name": "once.txt", "text": "只写一次"}))
        else:
            failures += 1
            await http_failure(writer)

    async with application(project, respond, max_steps=2, permission_mode="workspace-write") as (app, requests, _, closed):
        session = await seed(app)
        handle, result, _ = await turn(app, session=session)
        assert result["state"] == "failed" and result["code"] == "context_window_exceeded", result
        facts = [event for event in await events(app, session) if event.get("turn_id") == handle.turn_id]
        assert invocations == 1 and failures == 2
        assert (project[1] / "once.txt").read_text() == "只写一次"
        assert len(selected(facts, "tool_result")) == 1
        assert len(selected(facts, "compaction/start")) == len(selected(facts, "compaction/replace")) == 1
        assert len(selected(facts, "step_start")) == 2
        ordinary = [event for event in selected(facts, "model_input") if event.get("purpose") == "conversation"]
        assert len(ordinary) == 3 and ordinary[-1]["step"] == ordinary[-2]["step"] == 2
        assert len({request["turn_id"] for request in requests[-3:]}) == 1
        assert len(closed) == len(requests)


def wire_images(payload):
    return [base64.b64decode(part["image_url"].split(",", 1)[1], validate=True)
            for item in payload["input"] if isinstance(item.get("content"), list)
            for part in item["content"] if part.get("type") == "input_image"]


@bounded
async def test_ac_cp_011(project):
    from dsh_lua import ImageInput, read_model_request

    scenario = RecoveryGateway()
    async with application(project, scenario) as (app, requests, payloads, _):
        first, result, _ = await turn(app, OLD, images=(ImageInput(PNG_A), ImageInput(PNG_A)))
        assert result["state"] == "succeeded"
        await turn(app, "旧图之后的用户输入", first.session_id)
        _, result, frames = await turn(app, session=first.session_id, images=(ImageInput(PNG_B), ImageInput(PNG_B)))
        assert result["state"] == "succeeded", result
        facts = await events(app, first.session_id)
        auxiliary = [payload for payload in payloads if is_auxiliary(payload)]
        assert [image for payload in auxiliary for image in wire_images(payload)] == [PNG_A, PNG_A]
        assert wire_images(payloads[-1]) == [PNG_B, PNG_B]
        public = encoded(facts + frames)
        for data in (PNG_A, PNG_B):
            assert base64.b64encode(data).decode() not in public
        assert TOKEN not in public
        info = await app.invoke("project_info", {})
        image_requests = [event for event in selected(facts, "model_input") if event.get("purpose") == "compaction"]
        rebuilt = [await read_model_request(project[0], info["project_id"], event["event_id"]) for event in image_requests]
        actual_images = [base64.b64decode(image["data"], validate=True) for request in rebuilt
                         for message in request["request"]["messages"] for image in message.get("images", [])]
        assert actual_images == [PNG_A, PNG_A]
    exported = await history(project[0], "export_transcript", {"project_id": info["project_id"],
        "root_session_id": first.session_id, "max_bytes": 5_000_000})
    for data in (PNG_A, PNG_B):
        digest = hashlib.sha256(data).hexdigest()
        assert any(path.is_file() and path.read_bytes() == data for path in Path(exported["path"]).rglob("*")
                   if digest in path.name)
        asset = project[0] / "projects" / info["project_id"] / "assets" / "sha256" / digest[:2] / digest
        assert asset.read_bytes() == data


@pytest.mark.parametrize("case", ["no_window", "only_current", "protected_still_large"])
@bounded
async def test_ac_cp_012(project, case):
    scenario = RecoveryGateway(retry_failure=True)
    options = {"max_context": None} if case == "no_window" else {}
    async with application(project, scenario, **options) as (app, requests, _, closed):
        session = await seed(app) if case != "only_current" else None
        handle, result, _ = await turn(app, session=session)
        assert result["state"] == "failed" and result["code"] == "context_window_exceeded", result
        facts = await events(app, handle.session_id)
        auxiliary = [request for request in requests if request.get("purpose") == "compaction"]
        assert bool(auxiliary) == (case == "protected_still_large")
        assert len(selected(facts, "compaction/start")) == (1 if case == "protected_still_large" else 0)
        assert scenario.retries == (1 if case == "protected_still_large" else 0)
        assert all(any(message.get("text") == CURRENT for message in request["messages"])
                   for request in requests if request.get("purpose") == "conversation" and request["turn_id"] == handle.turn_id)
        listing = await app.invoke("list_sessions", {"project_id": (await app.invoke("project_info", {}))["project_id"]})
        assert len(listing["sessions"]) == 1
        assert len(closed) == len(requests)


@bounded
async def test_ac_cp_013(project):
    """父摘要持锁时子仍可结算，通知只能在下一安全步骤接纳一次。"""
    from dsh_lua import ApplicationError, RunInput

    child_entered, child_release = asyncio.Event(), asyncio.Event()
    summary_entered, summary_release = asyncio.Event(), asyncio.Event()
    root_count, failed, summary_count = 0, False, 0

    async def respond(payload, writer, reader):
        nonlocal root_count, failed, summary_count
        if is_auxiliary(payload):
            summary_count += 1
            if summary_count == 1:
                summary_entered.set()
                await summary_release.wait()
            await sse(writer, completed(SUMMARY))
        elif any(item.get("content") == "代理「lead」发送消息：\n子任务独立原句" for item in payload["input"]):
            child_entered.set()
            await child_release.wait()
            await sse(writer, completed("子任务完成且结果原文保留"))
        elif CURRENT not in content_text(payload):
            await sse(writer, completed("旧轮已结束"))
        else:
            root_count += 1
            if root_count == 1:
                await sse(writer, tool_completed("child-during-compaction", "subagent", {
                    "description": "独立核验，不接收父历史", "prompt": "子任务独立原句", "name": "independent"}))
            elif not failed:
                failed = True
                await http_failure(writer)
            elif root_count == 3:
                await sse(writer, tool_completed("safe-next-step"))
            else:
                await sse(writer, completed("已接纳唯一子完成通知"))

    async with application(project, respond) as (app, requests, _, closed):
        session = await seed(app)
        handle = await app.start_turn(RunInput(CURRENT, session_id=session))
        try:
            await reached(child_entered)
            await reached(summary_entered)
            relation = await app.invoke("get_delegation", {"parent_session_id": session,
                "parent_turn_id": handle.turn_id, "call_id": "child-during-compaction"})
            info = await app.invoke("project_info", {})
            before = await events(app, session)
            start = selected(before, "compaction/start")[0]
            assert not selected(before, "compaction/replace")
            child_release.set()
            cursor, observed = 0, []
            while not any(event["kind"] == "inbox_pending"
                          and event.get("source", {}).get("kind") == "subagent" for event in observed):
                page = await app.invoke("follow_tree_events", {"root_session_id": session,
                    "after_event_id": cursor, "limit": 10000})
                assert page["events"], "父摘要仍在运行，待消息必须可持久追读"
                cursor = page["next_after_event_id"]
                observed.extend(page["events"])
            root_facts = await events(app, session)
            pending = selected(root_facts, "inbox_pending")
            assert len(pending) == 1 and not selected(root_facts, "inbox_claimed")
            assert selected(root_facts, "compaction/start") == [start]
            assert not selected(root_facts, "compaction/replace")
            tree = await app.invoke("read_tree_events", {"project_id": info["project_id"],
                "root_session_id": session, "after_event_id": 0, "limit": 10000})
            finished = selected(tree["events"], "activation_finished")
            assert len(finished) == 1
            assert finished[0]["source"]["run_id"] == pending[0]["source"]["run_id"]
            child_requests = [request for request in requests if request["session_id"] == relation["child_session_id"]]
            assert len(child_requests) == 1 and len(child_requests[0]["messages"]) == 1
            initial = child_requests[0]["messages"][0]
            assert initial["role"] == "user" and initial["text"].split("\n\n", 1)[0] == "代理「lead」发送消息：\n子任务独立原句"
            assert "结果和相关证据" in initial["text"]
            assert initial["source"]["kind"] == "agent-message"
            assert initial["source"]["sender_session_id"] == session
            assert initial["source"]["target_session_id"] == relation["child_session_id"]
            summary_release.set()
            assert (await handle.result())["state"] == "succeeded"
            assert (await app.invoke("wait", {"session_id": session}))["state"] == "succeeded"
            final = await events(app, session)
            assert len(selected(final, "inbox_claimed")) == 1
            replacement = selected(final, "compaction/replace")[0]
            assert replacement["retained_seqs"] == start["retained_seqs"]
            root_requests = [request for request in requests if request["session_id"] == session
                             and request.get("purpose") == "conversation" and request["turn_id"] == handle.turn_id]
            assert not any(message.get("source") for message in root_requests[-2]["messages"])
            notices = [message for message in root_requests[-1]["messages"]
                       if message.get("source", {}).get("kind") == "subagent"]
            assert len(notices) == 1 and notices[0]["source"]["run_id"] == relation["run_id"]
            with pytest.raises(ApplicationError) as issue:
                await app.start_turn(RunInput("不得续聊一次性子", session_id=relation["child_session_id"]))
            assert issue.value.code == "subagent_not_resumable"
            assert len(closed) == len(requests)
        finally:
            child_release.set()
            summary_release.set()


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--compaction-worker":
    asyncio.run(compaction_worker(json.loads(sys.argv[2])))
