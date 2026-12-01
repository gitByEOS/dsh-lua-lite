"""AC-SA-038：同回环经实际DSH SDK发布进程与安装CLI对照。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

_SPEC = spec_from_file_location("continuable_parity_helpers", Path(__file__).with_name("test_compaction.py"))
helpers = module_from_spec(_SPEC)
_SPEC.loader.exec_module(helpers)
installed_wheel = helpers.installed_wheel
bounded = helpers.bounded

PROMPT = "独立续聊材料015：只保留本子会话历史"
CHILD_FIRST = "子首轮记忆015"
CHILD_NEXT = "子续聊结论015"
FINAL = "最终续聊答案015"
FOLLOWUP = "原worker继续核验015"


def roots():
    configured = os.environ.get("DSH_UPSTREAM_BUILD")
    assert configured, "请显式提供隔离上游发布构建，缺失不算通过"
    return Path(configured)


def plaintext(payload):
    result = []
    for item in payload.get("messages", payload.get("input", [])):
        content = item.get("content")
        if isinstance(content, str):
            result.append(content)
        elif isinstance(content, list):
            result.extend(block.get("text", "") for block in content if block.get("type") in {"text", "input_text"})
    return "\n".join(result)


def outputs(payload):
    if "input" in payload:
        return {item["call_id"]: json.loads(item["output"]) for item in payload["input"]
                if item.get("type") == "function_call_output"}
    return {block["tool_use_id"]: block["content"] for item in payload["messages"]
            for block in item.get("content", []) if isinstance(block, dict) and block.get("type") == "tool_result"}


async def packet(writer, protocol, *, body=None, name=None, call_id=None, arguments=None):
    if protocol == "responses":
        event = helpers.completed(body) if name is None else helpers.tool_completed(call_id, name, arguments)
        await helpers.sse(writer, event)
        return
    blocks = ([{"type": "text", "text": body}] if name is None else
              [{"type": "tool_use", "id": call_id, "name": name, "input": arguments}])
    events = [{"type": "message_start", "message": {"id": call_id or "fixture", "type": "message",
               "role": "assistant", "model": "deepseek-v4-flash", "content": [],
               "usage": {"input_tokens": 12, "output_tokens": 1}}}]
    for index, block in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index,
                       "content_block": {"type": "text", "text": ""} if name is None else block})
        if name is None:
            events.append({"type": "content_block_delta", "index": index,
                           "delta": {"type": "text_delta", "text": body}})
        events.append({"type": "content_block_stop", "index": index})
    events.extend([{"type": "message_delta", "delta": {"stop_reason": "end_turn" if name is None else "tool_use"},
                    "usage": {"output_tokens": 8}}, {"type": "message_stop"}])
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
    for event in events:
        writer.write(b"event: " + event["type"].encode() + b"\ndata: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n")
    await writer.drain()


class Scenario:
    """两端共用消息与工具决策，不从保存轨迹产生答复。"""

    def __init__(self):
        self.requests, self.errors = [], []
        self.child_requests = []
        self.state = "initial"

    async def respond(self, payload, writer, protocol):
        self.requests.append(payload)
        content, results = plaintext(payload), outputs(payload)
        if PROMPT in content:
            self.child_requests.append(payload)
            if self.state == "initial" and len(self.child_requests) == 1:
                await packet(writer, protocol, body=CHILD_FIRST)
            else:
                assert CHILD_FIRST in content and FOLLOWUP in content
                if self.state == "restore":
                    assert "冷恢复显式续聊015" in content
                await packet(writer, protocol, body=CHILD_NEXT)
            return
        if self.state == "restore" and "restore-parity" not in results:
            await packet(writer, protocol, name="send_message", call_id="restore-parity", arguments={
                "agent": "worker", "message": "冷恢复显式续聊015"})
        elif self.state == "restore":
            await packet(writer, protocol, body=FINAL)
        elif "create-parity" not in results:
            await packet(writer, protocol, name="subagent", call_id="create-parity", arguments={
                "description": "独立记忆并等待后续核验", "prompt": PROMPT, "name": "worker"})
        elif CHILD_FIRST in content and "continue-parity" not in results:
            await packet(writer, protocol, name="send_message", call_id="continue-parity", arguments={
                "agent": "worker", "message": FOLLOWUP})
        else:
            await packet(writer, protocol, body=FINAL if CHILD_NEXT in content else "父等待子完成015")


async def run(command, workspace, environment):
    process = await asyncio.create_subprocess_exec(*map(str, command), cwd=workspace, env=environment,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 35)
        assert process.returncode == 0, (stdout.decode(), stderr.decode())
        return stdout, stderr
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@bounded
async def test_ac_sa_038(tmp_path):
    build = roots()
    assert os.environ.get("DSH_UPSTREAM_NODE"), "请显式提供上游构建使用的Node"
    node = Path(os.environ["DSH_UPSTREAM_NODE"])
    executable = Path(os.environ.get("DSH_LUA_EXECUTABLE", str(Path(sys.executable).with_name("dsh-lua"))))
    for path in (node, executable, build / "apps/cli/lib/bin.js", build / "packages/sdk/client/lib/index.js"):
        assert path.is_file(), f"实际发布入口缺失，不能以静态轨迹通过：{path}"
    patch = tmp_path / "continuable.patch.yml"
    patch.write_text("- insert:\n" + "".join(
        f"    - id: {name}\n      name: '{(build / path / 'lib/index.js').as_posix()}'\n" + config
        for name, path, config in (
            ("session-query-sqlite", "packages/session-query/session-query-sqlite", "      config:\n        path: ':memory:'\n        openAt: never\n"),
            ("subagent", "packages/subagent/subagent", ""),
            ("subagent-spawn-in-process", "packages/subagent/subagent-spawn-in-process", "      config:\n        providerName: spawn\n"),
            ("tool-subagent-control", "packages/subagent/tool-subagent-control", "      config:\n        interrupt: false\n"),
            ("tool-subagent", "packages/subagent/tool-subagent", "      config:\n        provider: spawn\n        toolName: subagent\n"))), encoding="utf-8")
    for side in ("upstream", "local"):
        (tmp_path / side).mkdir()
    scenario, handlers = Scenario(), set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode().splitlines()
            protocol = "responses" if "/responses " in headers[0] else "messages"
            assert "/v1/responses " in headers[0] or "/v1/messages " in headers[0], headers[0]
            length = next(int(line.split(":", 1)[1]) for line in headers if line.lower().startswith("content-length:"))
            await scenario.respond(json.loads(await reader.readexactly(length)), writer, protocol)
        except asyncio.IncompleteReadError as error:
            if error.partial:
                scenario.errors.append(repr(error))
        except Exception as error:
            scenario.errors.append(repr(error))
        finally:
            handlers.discard(task)
            writer.close()
            await writer.wait_closed()

    environment = {"PATH": str(node.parent) + os.pathsep + os.defpath + ":/usr/local/bin",
                   "HOME": str(tmp_path), "DSH_TELEMETRY_DISABLED": "1"}
    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        endpoint = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        upstream_stdout, upstream_stderr = await run([node, Path(__file__).with_name("continuable_upstream_observe.mjs"),
            build, tmp_path / "upstream", endpoint, patch, "initial"], tmp_path / "upstream", environment)
        upstream = json.loads(upstream_stdout)
        assert not scenario.errors, scenario.errors
        assert len(scenario.child_requests) == 2, json.dumps({"requests": [{"text": plaintext(request), "outputs": outputs(request)} for request in scenario.requests], "waited": upstream["waited"], "result": upstream["result"]}, ensure_ascii=False)
        upstream_requests = list(scenario.requests)
        scenario.requests.clear()
        scenario.child_requests.clear()
        local_stdout, local_stderr = await run([executable, "run", "--workspace", tmp_path / "local",
            "--format", "jsonl", "--", "创建worker并完成后继续同一子会话015"], tmp_path / "local", environment | {
                "DSH_LUA_HOME": str(tmp_path / "local-home"), "DSH_BASE_URL": endpoint,
                "DSH_API_KEY": "parity-fixture", "MODEL": "deepseek-v4-flash[16384]", "EFFORT": "high"})
        assert not scenario.errors, scenario.errors
        assert len(scenario.child_requests) == 2
        local_requests = list(scenario.requests)
        frames = [json.loads(line) for line in local_stdout.splitlines()]
        scenario.requests.clear()
        scenario.child_requests.clear()
        scenario.state = "restore"
        resumed = await asyncio.create_subprocess_exec(*map(str, [node,
            Path(__file__).with_name("continuable_upstream_observe.mjs"), build, tmp_path / "upstream",
            endpoint, patch, "restore", upstream["sessionId"]]), cwd=tmp_path / "upstream", env=environment,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            line = await asyncio.wait_for(resumed.stdout.readline(), 15)
            assert line, (await resumed.stderr.read()).decode()
            assert json.loads(line) == {"kind": "resumed", "sessionId": upstream["sessionId"]}
            assert scenario.requests == [], "新SDK进程仅resume不得自动发模型"
            resumed.stdin.write(b'{"action":"continue"}\n')
            await resumed.stdin.drain()
            restored_stdout, restored_stderr = await asyncio.wait_for(resumed.communicate(), 25)
            assert resumed.returncode == 0, restored_stderr.decode()
            restored_upstream = json.loads(restored_stdout)
        finally:
            if resumed.returncode is None:
                resumed.kill()
                await resumed.wait()
        assert not scenario.errors, scenario.errors
        assert len(scenario.child_requests) == 1
        cold_upstream_child = scenario.child_requests[0]
        assert restored_upstream["result"]["finishReason"] == "completed"
        assert FINAL in json.dumps(restored_upstream["notifications"], ensure_ascii=False)
        cold_upstream_requests = list(scenario.requests)
        scenario.requests.clear()
        scenario.child_requests.clear()
        restored_local_stdout, _ = await run([executable, "run", "--workspace", tmp_path / "local",
            "--session", frames[0]["session_id"], "--format", "jsonl", "--", "冷恢复后继续worker同一子会话015"],
            tmp_path / "local", environment | {"DSH_LUA_HOME": str(tmp_path / "local-home"),
                "DSH_BASE_URL": endpoint, "DSH_API_KEY": "parity-fixture",
                "MODEL": "deepseek-v4-flash[16384]", "EFFORT": "high"})
        assert not scenario.errors, scenario.errors
        assert len(scenario.child_requests) == 1
        restored_frames = [json.loads(line) for line in restored_local_stdout.splitlines()]
        assert restored_frames[-1]["state"] == "succeeded" and restored_frames[-1]["text"] == FINAL
    assert upstream["result"]["finishReason"] == "completed"
    frames = [json.loads(line) for line in local_stdout.splitlines()]
    assert len([frame for frame in frames if frame["kind"] == "result"]) == 1
    assert frames[-1]["state"] == "succeeded" and frames[-1]["text"] == FINAL
    root_assistants = [notification["params"]["event"] for notification in upstream["notifications"]
                       if notification["method"] == "session.event" and notification["params"]["sessionId"] == upstream["sessionId"]
                       and notification["params"]["event"]["type"] == "assistant/message"]
    assert FINAL in json.dumps(root_assistants, ensure_ascii=False)
    # 上游正式工具渲染隐藏内部messageId，只按公开送达回执及真实输入验收
    upstream_events = [notification["params"]["event"] for notification in upstream["notifications"]
                       if notification["method"] == "session.event"]
    delivered = [event for event in upstream_events if event["type"] == "tool/result"
                 and event["data"]["message"].get("toolCallId") == "continue-parity"]
    assert len(delivered) == 1 and delivered[0]["data"]["message"]["isError"] is False
    assert delivered[0]["data"]["message"]["content"] == [{"type": "text", "text": "message delivered to agent worker"}]
    received = [value for request in local_requests for value in outputs(request).values()]
    assert "messageId" in json.dumps(received, ensure_ascii=False)
    catalog = [event for event in upstream_events if event["type"] == "subagent/catalog"]
    assert len(catalog) == 1 and catalog[0]["data"]["mode"] == "continuable"
    child_id = catalog[0]["data"]["childId"]
    model_children = [request for request in upstream_requests if PROMPT in plaintext(request)]
    assert {request["dsh_session_log"]["session"]["id"] for request in model_children} == {child_id}
    assert cold_upstream_child["dsh_session_log"]["session"]["id"] == child_id
    recorded = await helpers.history(tmp_path / "local-home", "read_tree_events", {
        "project_id": frames[0]["project_id"], "root_session_id": frames[0]["session_id"],
        "after_event_id": 0, "limit": 10000})
    activations = [event for event in recorded["events"] if event["kind"] == "activation_created"]
    assert len(activations) == 3
    assert len({event["session_id"] for event in activations}) == 1
    assert len({event["source"]["run_id"] for event in activations}) == 3
    assert len([event for event in recorded["events"] if event["kind"] == "subagent/descriptor"]) == 1
    assert not handlers
    artifacts = {
        "upstream-initial.json": upstream, "upstream-restored.json": restored_upstream,
        "upstream-initial-requests.json": upstream_requests, "upstream-restored-requests.json": cold_upstream_requests,
        "local-initial-requests.json": local_requests, "local-restored-requests.json": scenario.requests,
    }
    for filename, value in artifacts.items():
        (tmp_path / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    (tmp_path / "local-initial.jsonl").write_bytes(local_stdout)
    (tmp_path / "local-restored.jsonl").write_bytes(restored_local_stdout)
    (tmp_path / "upstream-initial.stderr").write_bytes(upstream_stderr)
    (tmp_path / "local-initial.stderr").write_bytes(local_stderr)
