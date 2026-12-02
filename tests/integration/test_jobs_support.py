"""后台任务验收夹具：仅替代模型及显式可信宿主能力。"""

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from copy import deepcopy
from functools import wraps
import importlib.metadata
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import sys

import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 70))
    return run


@pytest.fixture(autouse=True)
def installed_wheel():
    import dsh_lua

    location = Path(dsh_lua.__file__).resolve()
    distribution = importlib.metadata.distribution("dsh-lua")
    assert "site-packages" in location.parts, f"必须使用安装wheel：{location}"
    direct = distribution.read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable"), "禁止editable安装"


@pytest.fixture
def project(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "visible.txt").write_text("原始内容", encoding="utf-8")
    return tmp_path / "home", workspace


async def reached(event):
    await asyncio.wait_for(event.wait(), 8)


def call(name, arguments=None, call_id=None):
    identity = call_id or name
    if not identity.isascii():
        identity = "call-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
    return {"id": identity, "name": name, "arguments": arguments or {}}


def batch(*calls):
    return {"kind": "tool_calls", "calls": list(calls)}


def results(request):
    return [item for item in request["messages"] if item["role"] == "tool"]


def tool_result(request, call_id):
    return next(item["result"] for item in reversed(results(request)) if item["tool_call_id"] == call_id)


class ToolDialogue:
    """每次用户输入精确执行一批工具，通知轮不重复执行副作用。"""

    def __init__(self):
        self.commands = {}
        self.requests = []
        self.observed = defaultdict(asyncio.Event)

    async def __call__(self, request):
        self.requests.append(deepcopy(request))
        users = [item for item in request["messages"] if item["role"] == "user"]
        latest = users[-1]
        key = latest.get("text", "")
        command = self.commands.get(key)
        if command is not None and not latest.get("source"):
            calls = command["calls"]
            ids = {entry["id"] for entry in calls}
            later = request["messages"][request["messages"].index(latest) + 1:]
            if not ids.intersection(item.get("tool_call_id") for item in later):
                yield command
                return
            self.observed[key].set()
        yield "已完成核验"

    async def run(self, app, *calls, session_id=None, prompt=None):
        key = prompt or "核验工具：" + str(len(self.commands))
        self.commands[key] = batch(*calls)
        if session_id is not None:
            await app.invoke("wait", {"session_id": session_id})
        handle = await app.start_turn(RunInput(key, session_id=session_id))
        outcome = await handle.result()
        assert outcome["state"] == "succeeded", outcome
        matching = [request for request in self.requests if request["turn_id"] == handle.turn_id]
        returned = {entry["id"]: tool_result(matching[-1], entry["id"]) for entry in calls}
        return handle, returned


async def events(app, session_id, project_id=None):
    if project_id is None:
        project_id = (await app.invoke("project_info", {}))["project_id"]
    page = await app.invoke("read_session", {"project_id": project_id, "session_id": session_id})
    return page["events"]


def selected(facts, kind):
    return [item for item in facts if item["kind"] == kind]


def successful(outcome):
    assert outcome["state"] == "succeeded", outcome
    return outcome["value"]


async def job_operation(app, operation, owner, **arguments):
    return await app.invoke(operation, {"session_id": owner, **arguments})


PROBE_CATALOG = r'''
local catalog = require("profiles.backend")
local host = require("bridge.host")
catalog.plugins["probe-policy"] = { setup = function(ctx)
    ctx:provide("permission_policy", function(request)
        if request.operation == "jobs_probe" then return "allow" end
        local allowed = request.operation == "model" or request.access == "read"
            or request.access == "compute" or request.access == "write" or request.operation == "bash"
        return allowed and "allow" or "deny"
    end)
end }
catalog.plugins["jobs-probe"] = { inject = { tools = true, jobs = true }, setup = function(ctx)
    ctx.tools:register(ctx, {
        name = "jobs_probe", description = "执行可信任务并返回登记标识",
        input_schema = { type = "object", properties = {
            label = { type = "string" }, behavior = { type = "string" },
            chunks = { type = "array" }, invalid_owner = { type = "boolean" },
        }, required = host.array({ "label" }), additionalProperties = false },
        executor = { kind = "lua" },
    }, function(turn, call)
        local input = call.arguments
        local owner = input.invalid_owner and { session_id = "not-a-session", state = "running" } or turn
        local receipt = ctx.jobs:start(owner, {
            kind = "task", label = input.label, tool_call = { call_id = call.id },
            run = function(job)
                if input.behavior == "construct_fail" then error({ code = "probe_constructor_failed" }, 0) end
                if input.behavior == "construct_yield" then coroutine.yield() end
                local is_cancelled = false
                return {
                    cancel = function()
                        if input.behavior == "cancel_fail" then error({ code = "probe_cancel_failed" }, 0) end
                        is_cancelled = true
                    end,
                    done = function()
                        for _, chunk in ipairs(input.chunks or {}) do job.append(chunk.channel, chunk.text) end
                        if input.behavior == "failed" then error({ code = "probe_done_failed" }, 0) end
                        if input.behavior == "instant" then return { label = input.label, completed = true } end
                        if is_cancelled then return { label = input.label, stopped = true } end
                        return host.await("probe_done", { label = input.label })
                    end,
                }
            end,
        })
        return { state = "succeeded", value = receipt }
    end)
end }
return catalog
'''


class Producer:
    def __init__(self):
        self.entered = defaultdict(asyncio.Event)
        self.release = defaultdict(asyncio.Event)
        self.cancel_entered = defaultdict(asyncio.Event)
        self.cancel_release = defaultdict(asyncio.Event)
        self.calls = defaultdict(int)
        self.cancelled = defaultdict(int)
        self.hold_cancel = set()
        self.is_stubborn = set()
        self.finished = defaultdict(asyncio.Event)
        self.before_enter = None

    async def done(self, payload):
        label = payload["label"]
        self.calls[label] += 1
        if self.before_enter is not None:
            await self.before_enter(label)
        self.entered[label].set()
        try:
            await self.release[label].wait()
            return {"label": label, "completed": True}
        except asyncio.CancelledError:
            self.cancelled[label] += 1
            self.cancel_entered[label].set()
            if label in self.hold_cancel:
                await self.cancel_release[label].wait()
            if label not in self.is_stubborn:
                raise
            await self.release[label].wait()
            return {"label": label, "late": True}
        finally:
            self.finished[label].set()

    async def cancel(self, payload):
        label = payload["label"]
        self.cancel_entered[label].set()
        if label in self.hold_cancel:
            await self.cancel_release[label].wait()
        return True

    async def forbidden(self, _):
        raise AssertionError("同步构造器不得执行宿主操作")

    def spec(self, project, model, **options):
        home, workspace = project
        overlay = [{"op": "replace", "id": "permission-policy", "plugin": "probe-policy"},
                   {"op": "add", "id": "jobs-probe", "plugin": "jobs-probe"}]
        overlay += options.pop("caller_overlay", [])
        return ApplicationSpec(project_home=home, workspace=workspace, model_transport=model,
            catalog_source=PROBE_CATALOG, caller_overlay=overlay,
            host_operations={"probe_done": self.done, "probe_cancel": self.cancel,
                             "probe_forbidden": self.forbidden}, **options)

    def release_all(self):
        for event in (*self.release.values(), *self.cancel_release.values()):
            event.set()


async def start_job(app, model, label="工作", *, session_id=None, **arguments):
    request = call("jobs_probe", {"label": label, **arguments}, label)
    handle, returned = await model.run(app, request, session_id=session_id)
    receipt = successful(returned[request["id"]])
    assert set(receipt) == {"job_id"}, receipt
    return handle, receipt["job_id"]


async def shell(app, model, command, *, session_id=None, background=False, timeout_ms=None):
    arguments = {"command": command, "background": background}
    if timeout_ms is not None:
        arguments["timeout_ms"] = timeout_ms
    handle, returned = await model.run(app, call("bash", arguments), session_id=session_id)
    return handle, successful(returned["bash"])


def quote(path):
    return shlex.quote(str(path))


@asynccontextmanager
async def pipe_gate(directory, name="gate"):
    """父进程持有FIFO两端，命令在真实文件描述符等待明确放行。"""
    path = directory / name
    os.mkfifo(path)
    descriptor = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        yield path, lambda: os.write(descriptor, b"continue\n")
    finally:
        os.close(descriptor)


async def pipe_message(path):
    """事件循环读取内核管道，不使用轮询休眠推断命令启动。"""
    descriptor = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    data = bytearray()

    def consume():
        data.extend(os.read(descriptor, 4096))
        if b"\n" in data and not ready.done():
            ready.set_result(bytes(data).split(b"\n", 1)[0].decode())

    loop.add_reader(descriptor, consume)
    try:
        return await asyncio.wait_for(ready, 8)
    finally:
        loop.remove_reader(descriptor)
        os.close(descriptor)


def is_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@asynccontextmanager
async def gateway(respond):
    """仅回环HTTP服务，逐连接绑定请求和SSE输出。"""
    requests, errors, handlers = [], [], set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode().splitlines()
            length = next(int(line.split(":", 1)[1]) for line in headers if line.lower().startswith("content-length:"))
            request = json.loads(await reader.readexactly(length))
            requests.append(request)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
            await respond(request, writer)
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
            yield f"http://127.0.0.1:{port}", requests
        finally:
            active = tuple(handlers)
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
    assert not errors, errors


async def send_response(writer, *, text=None, calls=()):
    output = [{"type": "function_call", "call_id": item["id"], "name": item["name"],
               "arguments": json.dumps(item["arguments"], ensure_ascii=False)} for item in calls]
    if text is not None:
        output.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]})
    packet = {"type": "response.completed", "response": {"status": "completed", "output": output}}
    writer.write(b"data: " + json.dumps(packet, ensure_ascii=False).encode() + b"\r\n\r\n")
    await writer.drain()


async def cli(workspace, home, endpoint, *, format="jsonl", extra=(), prompt="后台任务CLI核验"):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("DSH_")}
    environment.update({"DSH_BASE_URL": endpoint, "MODEL": "jobs-loopback", "DSH_PROJECT_HOME": str(home)})
    executable = str(Path(sys.executable).with_name("dsh-lua"))
    return await asyncio.create_subprocess_exec(executable, "run", "--workspace", str(workspace),
        "--format", format, *extra, "--", prompt, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=workspace, env=environment)
