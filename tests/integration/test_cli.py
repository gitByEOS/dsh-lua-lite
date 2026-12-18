import asyncio
import base64
import hashlib
import json
import os
import shutil
import signal
import subprocess
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path
from time import monotonic_ns
from urllib.parse import urlsplit, urlunsplit


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 10))
    return run


def chunk(text):
    return json.dumps({"type": "response.output_text.delta", "delta": text})


def complete(text=None, output=None):
    if output is None:
        output = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}]
    return json.dumps({"type": "response.completed", "response": {"status": "completed", "output": output}})


async def send(writer, event):
    writer.write(f"data: {event}\r\n\r\n".encode())
    await writer.drain()


@asynccontextmanager
async def endpoint(respond, *, path="/v1/responses", host="127.0.0.1", authorization=None):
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
            assert headers[0] == f"POST {path} HTTP/1.1"
            if authorization is not None:
                assert f"authorization: {authorization}" in [line.lower() for line in headers[1:]]
            length = next(int(line.split(":", 1)[1]) for line in headers if line.lower().startswith("content-length:"))
            requests.append(json.loads(await reader.readexactly(length)))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
            await writer.drain()
            await respond(writer)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            errors.append(error)
        finally:
            handlers.discard(task)
            writer.close()
            try:
                await writer.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async with await asyncio.start_server(handle, host, 0) as server:
        port = server.sockets[0].getsockname()[1]
        authority = f"[{host}]" if ":" in host else host
        try:
            yield f"http://{authority}:{port}{path}", requests
        finally:
            for task in tuple(handlers):
                task.cancel()
            await asyncio.gather(*handlers, return_exceptions=True)
    assert not errors, errors


@asynccontextmanager
async def launch(workspace, url=None, *, format="jsonl", extra=(), output=None, prompt="你好", gateway=None, pass_fds=()):
    executable = os.environ.get("DSH_LUA_EXECUTABLE") or shutil.which("dsh-lua")
    assert executable and Path(executable).is_file(), "请先安装 dsh-lua 发布命令"
    env = {key: value for key, value in os.environ.items()
           if key not in {"DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_MAX_STEPS",
                          "DSH_MAX_PARALLEL_TOOL_CALLS"}}
    extra_env = dict(gateway or {})
    if url is not None:
        parsed = urlsplit(url)
        extra_env.setdefault("DSH_BASE_URL", urlunsplit((parsed.scheme, parsed.netloc, "", "", "")))
        extra_env.setdefault("MODEL", "回环模型")
    process = await asyncio.create_subprocess_exec(
        executable, "run", "--workspace", str(workspace), "--format", format,
        *extra, "--", prompt,
        stdin=asyncio.subprocess.PIPE, stdout=output if output is not None else asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, cwd=workspace, env=env | extra_env, pass_fds=pass_fds,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.communicate()


def task010_bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


async def task010_parent_terminal(process, seen):
    async for line in process.stdout:
        frame = json.loads(line)
        assert frame["version"] == 1
        seen.append(frame)
        assert frame["kind"] != "result", "子未完成时命令不得提前结算"
        event = frame.get("event", {})
        if event.get("kind") == "terminal" and event["session_id"] == seen[0]["session_id"]:
            return event
    raise AssertionError("没有读到父首轮终态")


def task010_endpoint_reply(requests, child_entered, child_release, parent_receipt):
    async def reply(writer):
        request = requests[-1]
        user_text = next(item["content"] for item in request["input"] if item.get("role") == "user")
        if user_text.split("\n\n", 1)[0] == "代理「lead」发送消息：\nCLI独立子任务010":
            child_entered.set()
            await child_release.wait()
            await send(writer, chunk("绝不能拼接的子原始正文010"))
            await send(writer, complete("绝不能拼接的子原始正文010"))
            return
        outputs = [item for item in request["input"] if item.get("type") == "function_call_output"]
        if not outputs:
            await send(writer, complete(output=[{
                "type": "function_call", "call_id": "cli_activation010", "name": "subagent",
                "arguments": json.dumps({"description": "独立验证命令", "prompt": "CLI独立子任务010",
                                         "name": "cli-child010"}, ensure_ascii=False),
            }]))
            return
        outcome = json.loads(outputs[0]["output"])
        assert outputs[0]["call_id"] == "cli_activation010"
        assert outcome == {"state": "succeeded", "value": {"kind": "activation", "name": "cli-child010"}}
        parent_receipt.set()
        is_followup = len([item for item in request["input"] if item.get("role") == "user"]) > 1
        text = "父后续完整正文010" if is_followup else "父首轮正文010"
        await send(writer, chunk(text[:2]))
        await send(writer, chunk(text[2:]))
        await send(writer, complete(text))
    return reply


@task010_bounded
async def test_ac_cl_010(tmp_path):
    configuration = tmp_path / "assembly.json"
    configuration.write_text(json.dumps({"caller_overlay": [{
        "op": "replace", "id": "permission-policy", "plugin": "permission-policy",
        "config": {"tools": {"read_file": "requires_approval"}},
    }]}), encoding="utf-8")
    secret = "审批拒绝前不能读取的正文010"
    (tmp_path / "private.txt").write_text(secret, encoding="utf-8")
    for policy in ("ask", "never"):
        requests = []

        async def reply(writer):
            outputs = [item for item in requests[-1]["input"] if item.get("type") == "function_call_output"]
            if outputs:
                assert outputs[-1]["call_id"] == "approval_read010"
                assert json.loads(outputs[-1]["output"]) == {"state": "failed", "code": "permission_denied"}
                await send(writer, complete("已拒绝读取010"))
            else:
                await send(writer, complete(output=[{
                    "type": "function_call", "name": "read_file", "call_id": "approval_read010",
                    "arguments": json.dumps({"name": "private.txt"}),
                }]))

        async with endpoint(reply) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url, extra=("--config", str(configuration), "--approval-policy", policy)) as process:
                # 不调用communicate，保证父进程不关闭stdin或发送任何字节。
                assert not process.stdin.is_closing()
                stdout, stderr = await asyncio.gather(process.stdout.read(), process.stderr.read())
                assert await process.wait() == 0, stderr.decode()
                frames = frames_from(stdout)
        events = [frame["event"] for frame in frames if frame["kind"] == "event"]
        pending = [event for event in events if event["kind"] == "approval_requested"]
        assert len(pending) == (1 if policy == "ask" else 0)
        resolved = [event for event in events if event["kind"] == "approval_resolved"]
        assert len(resolved) == len(pending)
        if pending:
            assert resolved[0]["request_id"] == pending[0]["request_id"] and resolved[0]["decision"] == "deny"
        denied = next(event for event in events if event["kind"] == "tool_result" and event["call_id"] == "approval_read010")
        assert denied["result"] == {"state": "failed", "code": "permission_denied"}
        assert not any(event["kind"] == "tool_started" for event in events)
        assert secret not in stdout.decode() and len(requests) == 2
        assert frames[-1]["kind"] == "result" and frames[-1]["state"] == "succeeded"


@task010_bounded
async def test_ac_cl_027(tmp_path):
    child_entered, child_release, parent_receipt = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests, seen = [], []

    async def reply(writer):
        await task010_endpoint_reply(requests, child_entered, child_release, parent_receipt)(writer)

    async with endpoint(reply) as (url, recorded):
        requests = recorded
        async with launch(tmp_path, url, prompt="根CLI请求010") as process:
            try:
                await task010_parent_terminal(process, seen)
                await asyncio.wait_for(child_entered.wait(), 3)
                assert parent_receipt.is_set()
                assert process.returncode is None
                process.send_signal(signal.SIGINT)
                stdout, stderr = await process.communicate()
                frames = seen + [json.loads(line) for line in stdout.splitlines()]
                assert process.returncode == 130, stderr.decode()
                assert [index for index, frame in enumerate(frames) if frame["kind"] == "result"] == [len(frames) - 1]
                assert frames[-1]["state"] == "cancelled"
                root = seen[0]["session_id"]
                child_terminals = [frame["event"] for frame in frames if frame.get("event", {}).get("kind") == "terminal"
                                   and frame["event"]["session_id"] != root]
                assert child_terminals and all(event["state"] == "cancelled" for event in child_terminals)
                assert all(event["root_session_id"] == root for event in child_terminals)
            finally:
                child_release.set()


@task010_bounded
async def test_ac_cl_028(tmp_path):
    child_entered, child_release, parent_receipt = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests, seen = [], []

    async def reply(writer):
        await task010_endpoint_reply(requests, child_entered, child_release, parent_receipt)(writer)

    async with endpoint(reply) as (url, recorded):
        requests = recorded
        async with launch(tmp_path, url, prompt="根CLI请求010") as process:
            try:
                first_terminal = await task010_parent_terminal(process, seen)
                await asyncio.wait_for(child_entered.wait(), 3)
                assert parent_receipt.is_set()
                child_release.set()
                stdout, stderr = await process.communicate()
                frames = seen + [json.loads(line) for line in stdout.splitlines()]
                assert process.returncode == 0, stderr.decode()
                assert [index for index, frame in enumerate(frames) if frame["kind"] == "result"] == [len(frames) - 1]
                assert frames[-1]["text"] == "父后续完整正文010"
                assert frames[-1]["turn_id"] != first_terminal["turn_id"]
                assert len([frame for frame in frames if frame["kind"] == "accepted"]) == 1
                later = [frame for frame in frames if frame["kind"] == "turn_accepted"]
                assert any(frame["session_id"] != seen[0]["session_id"] for frame in later)
                assert any(frame["turn_id"] == frames[-1]["turn_id"] for frame in later)
                assert all(frame["root_session_id"] == seen[0]["session_id"] for frame in later)
                events = [frame["event"] for frame in frames if frame["kind"] == "event"]
                notifications = [event for event in events if event["kind"] == "inbox"
                                 and event.get("source", {}).get("kind") == "subagent"]
                assert len(notifications) == 1
                initial = [event for event in events if event["kind"] == "inbox"
                           and event.get("source", {}).get("kind") == "agent-message"]
                assert len(initial) == 1
                assert initial[0]["text"].split("\n\n", 1)[0] == "代理「lead」发送消息：\nCLI独立子任务010"
                assert "结果和相关证据" in initial[0]["text"]
                assert initial[0]["source"]["sender_session_id"] == seen[0]["session_id"]
                assert initial[0]["source"]["target_session_id"] == initial[0]["session_id"]
                assert any(event["kind"] == "subagent_completed" for event in events)
                assert all(event["root_session_id"] == seen[0]["session_id"] for event in events)
            finally:
                child_release.set()


@task010_bounded
async def test_ac_cl_029(tmp_path):
    child_entered, child_release, parent_receipt = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests = []

    async def reply(writer):
        await task010_endpoint_reply(requests, child_entered, child_release, parent_receipt)(writer)

    async with endpoint(reply) as (url, recorded):
        requests = recorded
        async with launch(tmp_path, url, format="text", prompt="根CLI请求010") as process:
            try:
                first_text = "父首轮正文010".encode()
                first = await process.stdout.readexactly(len(first_text))
                assert first == first_text
                await asyncio.wait_for(child_entered.wait(), 3)
                assert parent_receipt.is_set()
                child_release.set()
                stdout, stderr = await process.communicate()
                text = (first + stdout).decode()
                assert process.returncode == 0, stderr.decode()
                assert "父首轮正文010" in text and "父后续完整正文010" in text
                assert "绝不能拼接的子原始正文010" not in text
                assert "[正文已更新]" not in text
            finally:
                child_release.set()


async def read_until(process, kind):
    async for line in process.stdout:
        frame = json.loads(line)
        assert frame["version"] == 1
        if frame["kind"] == kind:
            return frame
    raise AssertionError(f"缺少帧：{kind}")


def frames_from(raw):
    frames = [json.loads(line) for line in raw.splitlines()]
    assert all(frame["version"] == 1 for frame in frames)
    assert [index for index, frame in enumerate(frames) if frame["kind"] == "result"] == [len(frames) - 1]
    return frames


def test_ac_cl_019(tmp_path):
    async def run():
        image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/WuoAAAAASUVORK5CYII=')
        reference = tmp_path / 'reference.png'
        reference.write_bytes(image)
        other = b'\xff\xd8\xfftest-image\xff\xd9'
        detail = tmp_path / 'detail.jpg'
        detail.write_bytes(other)
        images = [image, other, image]
        expected = [{"media_type": kind, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                    for data, kind in ((image, 'image/png'), (other, 'image/jpeg'), (image, 'image/png'))]
        requests = []

        async def model(writer):
            request = requests[-1]
            content = request['input'][0]['content']
            assert content[0]['text'] == '识别原图'
            received = [base64.b64decode(block['image_url'].split(',', 1)[1], validate=True) for block in content[1:]]
            assert received == images
            if len(requests) == 1:
                call = {"type": "function_call", "call_id": "image_probe", "name": "read_file",
                        "arguments": '{"name":"missing.txt"}'}
                await send(writer, complete(output=[call]))
            else:
                assert len(requests) == 2
                await send(writer, complete('已识别'))

        async with endpoint(model) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url, prompt='识别原图', extra=('--image', str(reference), '--image', str(detail), '--image', str(reference))) as process:
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                frames = frames_from(stdout)
                assert frames[-1]['text'] == '已识别'
                inputs = [frame['event'] for frame in frames if frame.get('event', {}).get('kind') == 'input']
                assert inputs[0]['images'] == expected
                model_inputs = [frame['event'] for frame in frames if frame.get('event', {}).get('kind') == 'model_input']
                assert len(model_inputs) == 2 and all(event['messages'][0]['images'] == expected for event in model_inputs)
                assert all(base64.b64encode(data) not in stdout for data in images)
                assert str(reference).encode() not in stdout and str(detail).encode() not in stdout
            assert len(requests) == 2

    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_cl_020(tmp_path):
    async def run():
        empty, text, large, link, pipe = (tmp_path / name for name in ('empty', 'text.jpg', 'large.jpg', 'link.png', 'pipe'))
        empty.touch()
        text.write_text('不是图片')
        with large.open('wb') as file:
            file.truncate(5 * 1024 * 1024 + 1)
        link.symlink_to(text)
        os.mkfifo(pipe)

        async def unexpected(_writer):
            raise AssertionError('无效图片不应触发请求')

        async with endpoint(unexpected) as (url, requests):
            for path in (empty, text, large, link, pipe, tmp_path):
                async with launch(tmp_path, url, extra=('--image', str(path))) as process:
                    stdout, _ = await process.communicate()
                    frames = frames_from(stdout)
                    assert process.returncode == 2, path
                    assert len(frames) == 1 and frames[0]['code'] == 'invalid_image'
            valid = tmp_path / 'valid.jpg'
            valid.write_bytes(b'\xff\xd8\xffvalid\xff\xd9')
            image_flags = tuple(value for _ in range(9) for value in ('--image', str(valid)))
            async with launch(tmp_path, url, extra=image_flags) as process:
                stdout, _ = await process.communicate()
                assert process.returncode == 2 and frames_from(stdout)[-1]['code'] == 'image_budget_exceeded'
            large_valid = tmp_path / 'large-valid.jpg'
            large_valid.write_bytes(b'\xff\xd8\xff' + b'x' * (5 * 1024 * 1024 - 5) + b'\xff\xd9')
            total_flags = tuple(value for _ in range(5) for value in ('--image', str(large_valid)))
            async with launch(tmp_path, url, extra=total_flags) as process:
                stdout, _ = await process.communicate()
                assert process.returncode == 2 and frames_from(stdout)[-1]['code'] == 'image_budget_exceeded'
            assert not requests

    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_tl_012(tmp_path):
    async def run():
        image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/WuoAAAAASUVORK5CYII=')
        (tmp_path / 'tool.png').write_bytes(image)
        requests = []
        async def reply(writer):
            request = requests[-1]
            if len(requests) == 1:
                assert any(tool['name'] == 'read_image' for tool in request['tools'])
                call = {'type': 'function_call', 'call_id': 'look_image', 'name': 'read_image',
                        'arguments': '{"file_path":"tool.png"}'}
                await send(writer, complete(output=[call]))
            else:
                result = next(item for item in request['input'] if item.get('type') == 'function_call_output')
                assert result['call_id'] == 'look_image'
                picture_message = next(item for item in request['input'] if isinstance(item.get('content'), list))
                picture = picture_message['content'][1]['image_url']
                assert base64.b64decode(picture.split(',', 1)[1]) == image
                assert 'base64,' not in result['output']
                await send(writer, complete('已看到图片'))
        async with endpoint(reply) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url, prompt='用工具读取 tool.png') as process:
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                frames = frames_from(stdout)
                assert frames[-1]['text'] == '已看到图片'
                results = [frame['event'] for frame in frames if frame.get('event', {}).get('kind') == 'tool_result']
                assert results[0]['call_id'] == 'look_image' and results[0]['result']['state'] == 'succeeded'
                assert results[0]['result']['value']['images'][0]['sha256'] == hashlib.sha256(image).hexdigest()
                assert base64.b64encode(image) not in stdout
            assert len(requests) == 2
    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_cl_013(tmp_path):
    async def run():
        cases = (
            ("模型[1m]", (), 1_000_000),
            ("忽略的环境模型[1m]", ("--model", "模型[2048]"), 2048),
            ("模型[128K]", (), 128_000),
            ("模型[2M]", (), 2_000_000),
            ("模型", (), None),
        )

        async def reply(writer):
            block = {"type": "output_text", "text": "完成"}
            message = {"type": "message", "role": "assistant", "content": [block]}
            await send(writer, json.dumps({"type": "response.completed", "response": {
                "status": "completed", "output": [message],
            }}))

        async with endpoint(reply, path="/v1/responses") as (url, requests):
            base_url = url.removesuffix("/v1/responses")
            for model, extra, limit in cases:
                async with launch(tmp_path, gateway={"DSH_BASE_URL": base_url, "MODEL": model}, extra=extra) as process:
                    stdout, stderr = await process.communicate()
                    assert process.returncode == 0, stderr.decode()
                    inputs = [frame["event"] for frame in frames_from(stdout)
                              if frame.get("event", {}).get("kind") == "model_input"]
                    assert len(inputs) == 1
                    if limit is None:
                        assert "max_context" not in inputs[0]
                    else:
                        assert inputs[0]["max_context"] == limit
            assert len(requests) == len(cases)
            for request in requests:
                assert request["model"] == "模型"
                assert not {"max_context", "max_output_tokens"} & request.keys()

    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_cl_014(tmp_path):
    async def run():
        async def unexpected_request(_writer):
            raise AssertionError("非法配置不应触发模型请求")

        async with endpoint(unexpected_request) as (url, requests):
            for model in ("model[0]", "model[-2k]", "model[1.5m]", "model[1g]", "model[1m",
                          "[1m]", "model[1k][2m]", "model[9223372036854775808]", "model[9223372036855m]"):
                async with launch(tmp_path, url, extra=("--model", model)) as process:
                    stdout, _ = await process.communicate()
                    frames = frames_from(stdout)
                    assert process.returncode == 2, model
                    assert len(frames) == 1 and frames[0]["code"] == "invalid_max_context", model
            assert not requests

    asyncio.run(asyncio.wait_for(run(), 25))


@bounded
async def test_ac_cl_023(tmp_path):
    async def model(writer):
        call = {"type": "function_call", "call_id": "call_limit", "name": "read_file",
                "arguments": '{"name":"x.txt"}'}
        await send(writer, complete(output=[call]))

    async with endpoint(model) as (url, requests):
        async with launch(tmp_path, url, extra=("--max-steps", "1")) as process:
            stdout, stderr = await process.communicate()
            frames = frames_from(stdout)
            assert process.returncode == 1
            assert frames[-1]["code"] == "model_step_limit"
            assert "已达到本轮模型步骤上限" in stderr.decode()
        assert len(requests) == 1
        async with launch(tmp_path, url, gateway={"DSH_MAX_STEPS": "0"}) as process:
            stdout, _ = await process.communicate()
            frames = frames_from(stdout)
            assert process.returncode == 2 and frames[-1]["code"] == "invalid_max_steps"
        assert len(requests) == 1


@bounded
async def test_responses_gateway_tool_round_trip(tmp_path):
    requests = []
    call = {"type": "function_call", "id": "fc_fixture", "call_id": "call_fixture", "name": "create_file",
            "arguments": '{"name":"from-gateway.txt","text":"网关"}', "status": "completed"}
    reasoning = {"type": "reasoning", "id": "rs_fixture", "summary": [], "encrypted_content": "opaque-fixture"}

    async def model(writer):
        request = requests[-1]
        assert request["model"] == "网关模型"
        assert request["reasoning"] == {"effort": "high", "context": "all_turns", "summary": "auto"}
        assert request["parallel_tool_calls"] is False and request["store"] is False
        assert request["include"] == ["reasoning.encrypted_content"]
        assert any(tool["type"] == "function" and tool["name"] == "create_file" for tool in request["tools"])
        if len(requests) == 1:
            assert [item for item in request["input"] if item.get("role") not in {"developer", "system"}] == [{"role": "user", "content": "创建文本"}]
            items = [reasoning, call]
            await send(writer, json.dumps({"type": "response.function_call_arguments.delta", "delta": "{"}))
        else:
            assert len(requests) == 2
            assert request["input"][1:3] == [reasoning, call]
            output = next(item for item in reversed(request["input"]) if item.get("type") == "function_call_output")
            assert output["type"] == "function_call_output" and output["call_id"] == "call_fixture"
            assert json.loads(output["output"]) == {"state": "succeeded", "value": {"name": "from-gateway.txt"}}
            await send(writer, json.dumps({"type": "response.output_text.delta", "delta": "已创建"}))
            items = [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "已创建"}]}]
        await send(writer, json.dumps({"type": "response.completed", "response": {"status": "completed", "output": items}}))

    async with endpoint(model, path="/v1/responses", authorization="bearer fixture-token") as (url, recorded):
        requests = recorded
        config = {"DSH_BASE_URL": url.rsplit("/v1/", 1)[0].replace("127.0.0.1", "localhost"),
                  "MODEL": "网关模型", "EFFORT": "high", "DSH_API_KEY": "fixture-token"}
        async with launch(tmp_path, prompt="创建文本", gateway=config,
                          extra=("--permission-mode", "workspace-write")) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, stderr.decode()
            assert frames_from(stdout)[-1]["text"] == "已创建"
            assert b"opaque-fixture" not in stdout and b"fixture-token" not in stdout + stderr
    assert (tmp_path / "from-gateway.txt").read_text(encoding="utf-8") == "网关"


@bounded
async def test_responses_incomplete_does_not_execute_tools(tmp_path):
    async def model(writer):
        call = {"type": "function_call", "call_id": "call_incomplete", "name": "create_file",
                "arguments": '{"name":"forbidden.txt","text":"不得落盘"}'}
        await send(writer, json.dumps({"type": "response.output_item.done", "item": call}))
        await send(writer, json.dumps({"type": "response.incomplete", "response": {"status": "incomplete"}}))

    async with endpoint(model, path="/v1/responses") as (url, requests):
        async with launch(tmp_path, url, extra=("--permission-mode", "workspace-write")) as process:
            stdout, _ = await process.communicate()
            frames = frames_from(stdout)
            assert process.returncode == 1
            assert frames[-1]["code"] == "model_response_incomplete"
            assert not any(frame.get("event", {}).get("kind") == "tool_started" for frame in frames)
        assert len(requests) == 1
    assert not (tmp_path / "forbidden.txt").exists()


@bounded
async def test_responses_max_output_tokens_preserves_truncated_text(tmp_path):
    async def model(writer):
        await send(writer, chunk("截断前的长答复"))
        await send(writer, json.dumps({"type": "response.incomplete",
                                       "response": {"status": "incomplete",
                                                    "incomplete_details": {"reason": "max_output_tokens"}}}))

    async with endpoint(model, path="/v1/responses") as (url, requests):
        async with launch(tmp_path, url) as process:
            stdout, _ = await process.communicate()
            frames = frames_from(stdout)
            assert process.returncode == 0
            assert frames[-1]["state"] == "succeeded"
            assert frames[-1]["code"] == "max_tokens"
            assert frames[-1]["text"] == "截断前的长答复"
            assert not any(frame.get("event", {}).get("kind") == "tool_started" for frame in frames)
        assert len(requests) == 1


@bounded
async def test_prompt_creates_todo_html(tmp_path):
    from html.parser import HTMLParser

    prompt = "创建待办网页 todo.html，包含标题、输入框、添加按钮与待办列表"
    html = ('<!doctype html><html lang="zh-CN"><meta charset="UTF-8">'
            '<title>待办清单</title><h1>待办清单</h1><input id="task">'
            '<button id="add">添加</button><ul id="items"></ul>'
            '<script>document.querySelector("#add").onclick=()=>{const i=document.querySelector("#task");'
            'if(i.value.trim()){const li=document.createElement("li");li.textContent=i.value;'
            'document.querySelector("#items").append(li);i.value="";}}</script></html>')
    arguments = json.dumps({"name": "todo.html", "text": html}, ensure_ascii=False)
    requests = []

    async def model(writer):
        request = requests[-1]
        if len(requests) == 1:
            assert [item for item in request["input"] if item.get("role") not in {"developer", "system"}] == [{"role": "user", "content": prompt}]
            assert any(tool["name"] == "create_file" for tool in request["tools"])
            call = {"type": "function_call", "call_id": "call_todo", "name": "create_file", "arguments": arguments}
            await send(writer, complete(output=[call]))
        else:
            assert len(requests) == 2
            tool = next(item for item in request["input"] if item.get("type") == "function_call_output")
            assert tool["call_id"] == "call_todo"
            assert json.loads(tool["output"]) == {"state": "succeeded", "value": {"name": "todo.html"}}
            await send(writer, complete("已创建待办网页"))

    class Elements(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags = set()

        def handle_starttag(self, tag, attrs):
            self.tags.add(tag)

    async with endpoint(model) as (url, recorded):
        requests = recorded
        async with launch(tmp_path, url, prompt=prompt, extra=("--permission-mode", "workspace-write")) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, stderr.decode()
            frames = frames_from(stdout)
            assert frames[-1]["text"] == "已创建待办网页"
            assert [f["event"]["call_id"] for f in frames if f.get("event", {}).get("kind") == "tool_result"] == ["call_todo"]
    page = (tmp_path / "todo.html").read_text(encoding="utf-8")
    assert page == html
    elements = Elements()
    elements.feed(page)
    assert {"h1", "input", "button", "ul", "script"} <= elements.tags


@bounded
async def test_installed_cli_extra_completes_turn(tmp_path):
    async def model(writer):
        await send(writer, chunk("回复"))
        await send(writer, complete("回复"))

    async with endpoint(model) as (url, requests), launch(tmp_path, url) as process:
        stdout, stderr = await process.communicate()
        frames = frames_from(stdout)
        assert frames[0]["kind"] == "accepted"
        assert frames[-1]["state"] == "succeeded" and frames[-1]["text"] == "回复"
        assert frames[-1]["session_id"] == frames[0]["session_id"]
        assert process.returncode == 0 and not stderr
        assert len(requests) == 1
        assert [item for item in requests[0]["input"] if item.get("role") not in {"developer", "system"}] == [{"role": "user", "content": "你好"}]
        assert requests[0]["stream"] is True and requests[0]["model"] == "回环模型"


@bounded
async def test_ac_cl_003(tmp_path):
    finish = asyncio.Event()

    async def model(writer):
        await send(writer, chunk("首段"))
        await finish.wait()
        await send(writer, chunk("末段"))
        await send(writer, complete("首段末段"))

    async with endpoint(model) as (url, _), launch(tmp_path, url) as process:
        frame = await read_until(process, "preview")
        assert frame["text"] == "首段" and frame["revision"] == 1
        finish.set()
        stdout, _ = await process.communicate()
        assert frames_from(stdout)[-1]["text"] == "首段末段"
        assert process.returncode == 0


@bounded
async def test_ac_cl_004(tmp_path):
    finish = asyncio.Event()
    first = "首段".encode()

    async def model(writer):
        await send(writer, chunk("首段"))
        await finish.wait()
        await send(writer, chunk("末段"))
        await send(writer, complete("首段末段"))

    async with endpoint(model) as (url, _), launch(tmp_path, url, format="text") as process:
        assert await process.stdout.readexactly(len(first)) == first
        finish.set()
        stdout, _ = await process.communicate()
        assert stdout.decode() == "末段\n"
        assert process.returncode == 0


@bounded
async def test_ac_cl_005(tmp_path):
    async def model(writer):
        await send(writer, chunk("首段"))
        # 保留首帧后断开：传输中断对齐上游 TRANSPORT，保留截断文本，轮次以 interrupted 成功结束。
        await finish.wait()

    finish = asyncio.Event()
    async with endpoint(model) as (url, _), launch(tmp_path, url) as process:
        first = json.loads(await process.stdout.readline())
        assert first["kind"] == "accepted" and first["version"] == 1
        preview = await read_until(process, "preview")
        assert preview["text"] == "首段"
        finish.set()
        stdout, _ = await process.communicate()
        frames = frames_from(stdout)
        assert all(frame["kind"] in {"event", "preview", "result"} for frame in frames)
        assert frames[-1]["state"] == "succeeded" and frames[-1]["code"] == "interrupted"
        assert process.returncode == 0


@bounded
async def test_ac_cl_006(tmp_path):
    async def model(writer):
        await send(writer, chunk("预览"))
        await send(writer, '{"error":{"message":"私有诊断"}}')

    async with endpoint(model) as (url, _), launch(tmp_path, url) as process:
        stdout, stderr = await process.communicate()
        frames = frames_from(stdout)
        assert frames[0]["kind"] == "accepted"
        assert frames[-1]["state"] == "failed" and process.returncode == 1
        assert frames[-1]["code"] == "host_operation_failed"
        trace = frames[-1]["trace"]
        assert trace["model_steps"][0]["duration_ms"] <= trace["duration_ms"]
        assert "first_text_ms" in trace["model_steps"][0]
        assert "私有诊断" not in (stdout + stderr).decode()


@bounded
async def test_ac_cl_009(tmp_path):
    entered, finish = asyncio.Event(), asyncio.Event()

    async def model(writer):
        entered.set()
        await finish.wait()

    async with endpoint(model) as (url, _), launch(tmp_path, url) as process:
        try:
            accepted = await read_until(process, "accepted")
            await entered.wait()
            process.send_signal(signal.SIGINT)
            stdout, _ = await process.communicate()
            result = frames_from(stdout)[-1]
            assert result["state"] == "cancelled" and result["turn_id"] == accepted["turn_id"]
            step, = result["trace"]["model_steps"]
            assert "first_text_ms" not in step
            assert step["duration_ms"] <= result["trace"]["duration_ms"]
            assert process.returncode == 130
        finally:
            finish.set()


@bounded
async def test_ac_cl_012(tmp_path):
    async def model(writer):
        await send(writer, chunk("a" * 262144))
        await send(writer, complete("a" * 262144))

    read_fd, write_fd = os.pipe()
    try:
        async with endpoint(model) as (url, _), launch(
            tmp_path, url, extra=("--write-timeout", "0.1"), output=write_fd,
        ) as process:
            _, stderr = await asyncio.wait_for(process.communicate(), 4)
            assert process.returncode == 1
            assert "输出超时" in stderr.decode()
    finally:
        os.close(read_fd)
        os.close(write_fd)


@bounded
async def test_ac_cl_015(tmp_path):
    interval = []

    async def model(writer):
        interval.append(monotonic_ns())
        await asyncio.sleep(0.04)
        interval.append(monotonic_ns())
        await send(writer, chunk("回复"))
        await send(writer, complete("回复"))

    async with endpoint(model) as (url, _), launch(tmp_path, url) as process:
        stdout, stderr = await process.communicate()
        assert process.returncode == 0, stderr.decode()
        trace = frames_from(stdout)[-1]["trace"]
        assert {"version", "duration_ms", "model_steps", "tool_calls", "records", "start_seq", "end_seq"} <= set(trace)
        assert trace["version"] == 2 and trace["tool_calls"] == []
        assert trace["duration_ms"] >= (interval[1] - interval[0]) // 1_000_000


@bounded
async def test_ac_cl_016(tmp_path):
    entered, finish = asyncio.Event(), asyncio.Event()
    first_text_wait = 0

    async def model(writer):
        nonlocal first_text_wait
        start = monotonic_ns()
        await asyncio.sleep(0.04)
        first_text_wait = monotonic_ns() - start
        await send(writer, chunk("首正文"))
        entered.set()
        await finish.wait()
        await send(writer, chunk("末段"))
        await send(writer, complete("首正文末段"))

    async with endpoint(model) as (url, _), launch(tmp_path, url, prompt="不进入轨迹的提示词") as process:
        try:
            await entered.wait()
            assert (await read_until(process, "preview"))["text"] == "首正文"
            start = monotonic_ns()
            await asyncio.sleep(0.04)
            finish_wait = monotonic_ns() - start
        finally:
            finish.set()
        stdout, stderr = await process.communicate()
        assert process.returncode == 0, stderr.decode()
        trace = frames_from(stdout)[-1]["trace"]
        step, = trace["model_steps"]
        assert {"step", "start_ms", "first_text_ms", "duration_ms", "start_seq", "input_seq", "output_seq", "end_seq"} <= set(step)
        assert step["step"] == 1 and step["start_ms"] >= 0
        assert step["first_text_ms"] >= first_text_wait // 1_000_000
        # 两段耗时分别取整，比较差值时容许一毫秒误差。
        assert step["duration_ms"] - step["first_text_ms"] + 1 >= finish_wait // 1_000_000
        assert step["start_ms"] + step["duration_ms"] <= trace["duration_ms"]
        assert "不进入轨迹的提示词" not in json.dumps(trace, ensure_ascii=False)


def test_ac_cl_021(tmp_path):
    async def run():
        original = '<h1>secret-original</h1>'
        updated = '<h1>secret-updated</h1>'
        (tmp_path / 'todo.html').write_text(original)
        requests = []

        async def reply(writer):
            if len(requests) <= 2:
                name = 'read_file' if len(requests) == 1 else 'edit_file'
                arguments = {'name': 'todo.html'}
                if name == 'edit_file':
                    output = next(item for item in requests[-1]['input'] if item.get('type') == 'function_call_output')
                    read = json.loads(output['output'])['value']
                    arguments.update(old_text=original, new_text=updated, expected_sha256=read['sha256'])
                call = {'type': 'function_call', 'call_id': 'call_' + str(len(requests)),
                        'name': name, 'arguments': json.dumps(arguments)}
                await send(writer, complete(output=[call]))
            else:
                await send(writer, complete('修改完成'))

        async with endpoint(reply) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url, extra=('--permission-mode', 'workspace-write')) as process:
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                frames = frames_from(stdout)
        events = [frame['event'] if frame['kind'] == 'event' else frame for frame in frames if frame['kind'] not in ('preview', 'result')]
        trace = frames[-1]['trace']
        assert trace['version'] == 2 and 'actions' not in trace
        assert [record['seq'] for record in trace['records']] == [event['seq'] for event in events]
        assert all(isinstance(event['time'], int) and event['time'] > 0 for event in events)
        assert [event['seq'] for event in events] == list(range(1, len(events) + 1))
        by_seq = {event['seq']: event for event in events}
        for record in trace['records']:
            assert record['kind'] == by_seq[record['seq']]['kind']
            assert record['time'] == by_seq[record['seq']]['time']
            assert record['elapsed_ms'] == by_seq[record['seq']]['elapsed_ms']
        for step in trace['model_steps']:
            assert by_seq[step['input_seq']]['source_event_seqs'] == [step['start_seq']]
            assert by_seq[step['output_seq']]['source_event_seqs'] == [step['input_seq']]
            assert by_seq[step['end_seq']]['source_event_seqs'] == [step['start_seq']]
        assert [call['step'] for call in trace['tool_calls']] == [1, 2]
        assert [call['target'] for call in trace['tool_calls']] == ['todo.html', 'todo.html']
        for call in trace['tool_calls']:
            output = trace['model_steps'][call['step'] - 1]['output_seq']
            assert by_seq[call['call_seq']]['source_event_seqs'] == [output]
            assert by_seq[call['result_seq']]['source_event_seqs'] == [call['call_seq']]
            assert call['state'] == 'succeeded'
        assert original not in json.dumps(trace) and updated not in json.dumps(trace)
        assert (tmp_path / 'todo.html').read_text() == updated

    asyncio.run(asyncio.wait_for(run(), 25))


@bounded
async def test_rejected_endpoint_emits_only_final_frame(tmp_path):
    async with launch(tmp_path, "http://example.invalid/v1/responses") as process:
        stdout, stderr = await process.communicate()
        frames = frames_from(stdout)
        assert len(frames) == 1 and "turn_id" not in frames[0]
        assert "trace" not in frames[0]
        assert frames[0]["code"] == "invalid_endpoint" and process.returncode == 2
        assert stderr


def test_ac_cl_024(tmp_path):
    async def run():
        requests = []
        for name in ("first", "second"):
            (tmp_path / name).write_text(name)

        async def reply(writer):
            if len(requests) % 2:
                batch = [{"type": "function_call", "call_id": name, "name": "read_file",
                          "arguments": json.dumps({"name": name})} for name in ("first", "second")]
                await send(writer, complete(output=batch))
            else:
                await send(writer, complete("配置有效"))

        cases = (({}, (), 10), ({"DSH_MAX_PARALLEL_TOOL_CALLS": "1"}, (), 1),
                 ({"DSH_MAX_PARALLEL_TOOL_CALLS": "1"}, ("--max-parallel-tool-calls", "2"), 2),
                 ({"DSH_MAX_PARALLEL_TOOL_CALLS": "非法"}, ("--max-parallel-tool-calls", "2"), 2))
        async with endpoint(reply) as (url, recorded):
            requests = recorded
            for gateway, extra, capacity in cases:
                async with launch(tmp_path, url, gateway=gateway, extra=extra) as process:
                    stdout, stderr = await process.communicate()
                    assert process.returncode == 0, stderr.decode()
                    frames = frames_from(stdout)
                    assert frames[-1]["text"] == "配置有效"
                    events = [frame["event"] for frame in frames if frame["kind"] == "event"]
                    second_start = next(index for index, event in enumerate(events)
                                        if event["kind"] == "tool_started" and event["call_id"] == "second")
                    first_result = next(index for index, event in enumerate(events)
                                        if event["kind"] == "tool_result" and event["call_id"] == "first")
                    assert (first_result < second_start) == (capacity == 1)
            assert len(requests) == len(cases) * 2
    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_cl_025(tmp_path):
    async def run():
        async def unexpected(_writer):
            raise AssertionError("非法并发配置不应发模型请求")

        async with endpoint(unexpected) as (url, requests):
            for value in ("0", "-1", "1.5", "true", "非法", "", str(2**63)):
                async with launch(tmp_path, url, gateway={"DSH_MAX_PARALLEL_TOOL_CALLS": value}) as process:
                    stdout, _ = await process.communicate()
                    assert process.returncode == 2, value
                    frames = frames_from(stdout)
                    assert len(frames) == 1 and frames[0]["code"] == "invalid_max_parallel_tool_calls"
            for value in ("0", "-1", "1.5", "非法"):
                async with launch(tmp_path, url, gateway={"DSH_MAX_PARALLEL_TOOL_CALLS": "2"},
                                  extra=("--max-parallel-tool-calls", value)) as process:
                    stdout, stderr = await process.communicate()
                    assert process.returncode == 2, value
                    assert stdout == b"" and "必须是正整数" in stderr.decode()
            async with launch(tmp_path, url, extra=("--max-parallel-tool-calls", str(2**63))) as process:
                stdout, _ = await process.communicate()
                assert process.returncode == 2
                assert frames_from(stdout)[0]["code"] == "invalid_max_parallel_tool_calls"
            assert requests == []
    asyncio.run(asyncio.wait_for(run(), 25))


def test_ac_cl_026(tmp_path):
    async def run():
        requests = []
        names = [f"preview_{index}" for index in range(11)]
        for name in names:
            (tmp_path / name).write_text(name)

        async def model(writer):
            if len(requests) == 1:
                batch = [{"type": "function_call", "call_id": name, "name": "read_file",
                          "arguments": json.dumps({"name": name})} for name in names]
                await send(writer, complete(output=batch))
            else:
                assert len(requests) == 2
                results = [item for item in requests[-1]["input"] if item.get("type") == "function_call_output"]
                assert [item["call_id"] for item in results] == names
                assert [json.loads(item["output"])["value"]["text"] for item in results] == names
                await send(writer, complete("十一项全部完成"))

        async with endpoint(model) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url) as process:
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                frames = frames_from(stdout)
                assert frames[-1]["text"] == "十一项全部完成"
                results = [frame["event"] for frame in frames if frame.get("event", {}).get("kind") == "tool_result"]
                assert len(results) == 11 and {item["call_id"] for item in results} == set(names)
            assert len(requests) == 2
    asyncio.run(asyncio.wait_for(run(), 25))


@task010_bounded
async def test_ac_cl_041(tmp_path):
    configuration = tmp_path / "assembly.json"
    configuration.write_text(json.dumps({"caller_overlay": [{
        "op": "replace", "id": "permission-policy", "plugin": "permission-policy",
        "config": {"tools": {"read_file": "requires_approval"}},
    }]}), encoding="utf-8")
    secret = "批准后才能读到的正文041"
    (tmp_path / "private.txt").write_text(secret, encoding="utf-8")
    read_fd, write_fd = os.pipe()
    os.set_inheritable(read_fd, True)

    async def reply(writer):
        outputs = [item for item in requests[-1]["input"] if item.get("type") == "function_call_output"]
        if outputs:
            await send(writer, complete("已读到文件041"))
        else:
            await send(writer, complete(output=[{
                "type": "function_call", "name": "read_file", "call_id": "approval_read041",
                "arguments": json.dumps({"name": "private.txt"}),
            }]))

    requests = []
    try:
        async with endpoint(reply) as (url, recorded):
            requests = recorded
            async with launch(tmp_path, url, extra=(
                "--config", str(configuration), "--approval-policy", "ask", "--reply-fd", str(read_fd),
            ), pass_fds=(read_fd,)) as process:
                os.close(read_fd)
                read_fd = -1
                seen = []
                async for line in process.stdout:
                    frame = json.loads(line)
                    seen.append(frame)
                    event = frame.get("event") or {}
                    if event.get("kind") == "approval_requested":
                        os.write(write_fd, json.dumps({
                            "request_id": event["request_id"], "decision": "allow",
                        }).encode() + b"\n")
                        break
                else:
                    raise AssertionError("没有先刷出待审请求")
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                frames = seen + frames_from(stdout)
        events = [frame["event"] for frame in frames if frame.get("kind") == "event"]
        requested = [event for event in events if event["kind"] == "approval_requested"]
        resolved = [event for event in events if event["kind"] == "approval_resolved"]
        assert requested and resolved[0]["request_id"] == requested[0]["request_id"]
        assert resolved[0]["decision"] == "allow"
        assert frames.index(next(frame for frame in frames if frame.get("event", {}).get("kind") == "approval_requested")) < frames.index(
            next(frame for frame in frames if frame.get("event", {}).get("kind") == "approval_resolved"))
        result = next(event for event in events if event["kind"] == "tool_result" and event["call_id"] == "approval_read041")
        assert result["result"]["state"] == "succeeded" and secret in json.dumps(result["result"], ensure_ascii=False)
    finally:
        if read_fd >= 0:
            os.close(read_fd)
        os.close(write_fd)


@task010_bounded
async def test_ac_cl_042(tmp_path):
    async def reply(writer):
        outputs = [item for item in requests[-1]["input"] if item.get("type") == "function_call_output"]
        if outputs:
            await send(writer, complete("提问已作废042"))
        else:
            await send(writer, complete(output=[{
                "type": "function_call", "name": "ask_user", "call_id": "ask042",
                "arguments": json.dumps({"questions": [{"id": "note", "prompt": "写一句"}]}),
            }]))

    requests = []
    async with endpoint(reply) as (url, recorded):
        requests = recorded
        async with launch(tmp_path, url) as process:
            assert not process.stdin.is_closing()
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, stderr.decode()
            frames = frames_from(stdout)
    events = [frame["event"] for frame in frames if frame.get("kind") == "event"]
    resolved = [event for event in events if event["kind"] == "question_resolved"]
    assert len(resolved) == 1 and resolved[0]["state"] == "expired"
    assert frames[-1]["kind"] == "result" and frames[-1]["state"] == "succeeded"


def test_ac_cl_043(tmp_path):
    from dsh_lua.host.project_store import ProjectStore, workspace_project_id

    executable = os.environ.get("DSH_LUA_EXECUTABLE") or shutil.which("dsh-lua")
    assert executable and Path(executable).is_file(), "请先安装 dsh-lua 发布命令"
    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def seed():
        store = ProjectStore(home, workspace)
        try:
            info = await store.acquire()
            await store.append([
                {"session_id": "root", "root_session_id": "root", "depth": 0,
                 "parent_session_id": None, "parent_turn_id": None,
                 "parent_call_id": None, "run_id": None, "permission_mode": "read-only"},
            ], [{
                "kind": "input", "session_id": "root", "root_session_id": "root",
                "turn_id": "turn-root", "time": "2026-12-09T00:00:00Z", "elapsed_ms": 0,
                "text": "历史标题043",
            }])
            return info["project_id"]
        finally:
            await store.close()

    project_id = asyncio.run(seed())
    completed = subprocess.run(
        [executable, "history", "list", "--project", project_id, "--format", "jsonl"],
        cwd=workspace, capture_output=True, text=True,
        env={"PATH": os.environ["PATH"], "DSH_LUA_HOME": str(home)},
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["project_id"] == project_id == workspace_project_id(str(workspace.resolve()))
    assert (home / "projects" / project_id).is_dir()
    assert result["sessions"][0]["session_id"] == "root"
    assert result["sessions"][0]["title"] == "历史标题043"
