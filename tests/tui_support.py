"""非全屏界面的公共语义夹具；终端模式与真实回滚另由PTY验收。"""

import asyncio
from contextlib import asynccontextmanager
from functools import wraps
from importlib.metadata import distribution
import json
from pathlib import Path

import httpx
import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.channels.tui.app import TuiApp
from dsh_lua.channels.tui.controller import TuiController
from dsh_lua.host.model_http import make_transport


@pytest.fixture(autouse=True)
def installed():
    import dsh_lua
    assert "site-packages" in Path(dsh_lua.__file__).parts
    direct = distribution("dsh-lua").read_text("direct_url.json")
    assert direct is not None, "产品验收要求显式安装的非可编辑wheel"
    assert not json.loads(direct).get("dir_info", {}).get("editable")


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 40))
    return run


async def reached(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(0.01)


class RecordingOutput(DummyOutput):
    """只记录写入和可用尺寸，不冒充真实终端屏幕或回滚。"""

    def __init__(self, width=100, height=30):
        self.size = Size(rows=height, columns=width)
        self.writes = []

    def get_size(self):
        return self.size

    def write(self, data):
        self.writes.append(data)

    def write_raw(self, data):
        self.writes.append(data)


@asynccontextmanager
async def interface(tmp_path, model=None, *, profile="backend", project_id=None,
                    session_id=None, size=(100, 30), controller=None, statusline_command=None, **options):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    controller = controller or TuiController(
        ApplicationSpec(profile=profile, workspace=None if profile == "history" else workspace,
                        project_home=tmp_path / "home", model_transport=model, **options),
        project_id=project_id, session_id=session_id)
    with create_pipe_input() as pipe:
        app = TuiApp(controller, input=pipe, output=RecordingOutput(*size), statusline_command=statusline_command)
        running = asyncio.create_task(app.run_async())
        ready = asyncio.create_task(app.ready.wait())
        try:
            await asyncio.wait({running, ready}, timeout=12, return_when=asyncio.FIRST_COMPLETED)
            if running.done():
                await running
                raise AssertionError("输入会话在就绪前结束")
            assert ready.done(), "输入会话未就绪"
            assert controller.state.mode == "ready" and app.band.application.is_running, "输入会话未成功启动"
            yield app, pipe, controller
        finally:
            ready.cancel()
            await asyncio.gather(ready, return_exceptions=True)
            if not running.done():
                app.request_close()
            await asyncio.wait_for(running, 12)


def draft(app, text, cursor=None):
    app.band.buffer.document = Document(text, len(text) if cursor is None else cursor)


async def send(app, text):
    draft(app, text)
    await app.execute(text, consume=True)


async def press(pipe, sequence):
    pipe.send_text(sequence)
    await asyncio.sleep(0.6 if sequence == "\x1b" else 0.08)


def plain(value):
    return value.plain if hasattr(value, "plain") else str(value)


def printed(app):
    return "\n".join(app.printed)


def call(operation, call_id, **arguments):
    return {"id": call_id, "name": operation, "arguments": arguments}


def batch(*calls):
    return {"kind": "tool_calls", "calls": list(calls)}


def policy():
    return [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
             "config": {"tools": {"read_file": "requires_approval"}}}]


async def saved(tmp_path, workspace="workspace", *, child=False, turns=1):
    root_path = tmp_path / workspace
    root_path.mkdir(exist_ok=True)

    async def model(request):
        first = request["messages"][0]
        if child and first.get("source", {}).get("kind") == "agent-message":
            yield "子代理已保存"
        elif child and not any(item.get("role") == "tool" for item in request["messages"]):
            yield batch(call("subagent", "child", name="worker", description="保存子记录", prompt="子任务"))
        else:
            yield "根会话已保存正文"

    async with open_application(ApplicationSpec(workspace=root_path, project_home=tmp_path / "home", model_transport=model)) as backend:
        root = None
        for _ in range(turns):
            turn = await backend.start_turn(RunInput("原始用户输入", session_id=root))
            root = turn.session_id
            await turn.result()
        await backend.invoke("wait", {"session_id": root})
        project = (await backend.invoke("project_info", {}))["project_id"]
        headers = (await backend.invoke("list_sessions", {"project_id": project}))["sessions"]
    return project, root, headers


@asynccontextmanager
async def child_case(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "root.txt").write_text("根工具", encoding="utf-8")

    async def model(request):
        first = request["messages"][0]
        if first.get("source", {}).get("kind") == "agent-message":
            entered.set()
            await release.wait()
            yield "独立子答案"
        elif not any(item.get("role") == "tool" for item in request["messages"]):
            yield batch(call("subagent", "dispatch", name="worker", description="独立核验", prompt="子任务"),
                        call("read_file", "root-read", name="root.txt"))
        else:
            is_notification = any(item.get("source", {}).get("kind") == "subagent" for item in request["messages"])
            yield "父后续正文" if is_notification else "父首轮正文"

    async with interface(tmp_path, model) as (app, pipe, controller):
        try:
            await send(app, "并行根任务")
            await asyncio.wait_for(entered.wait(), 12)
            yield app, pipe, controller, release
        finally:
            release.set()


@asynccontextmanager
async def approval_case(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "read.txt").write_text("审批后的正文", encoding="utf-8")
    outcomes = []

    async def model(request):
        results = [item for item in request["messages"] if item.get("role") == "tool"]
        if results:
            outcomes.extend(results)
            yield "审批已结算"
        else:
            yield batch(call("read_file", "read-approval", name="read.txt"))

    async with interface(tmp_path, model, caller_overlay=policy()) as (app, pipe, controller):
        await send(app, "请求读取")
        await reached(lambda: bool(controller.state.approvals))
        request_id = next(iter(controller.state.approvals))
        await app.open_popup("ask", request_id)
        await reached(lambda: app.pop is not None and app.pop.data.kind == "approval")
        yield app, pipe, controller, request_id, outcomes


@asynccontextmanager
async def jobs_case(tmp_path):
    async def model(request):
        is_child = request["messages"][0].get("source", {}).get("kind") == "agent-message"
        if any(item.get("role") == "tool" for item in request["messages"]):
            yield "后台任务已登记"
        elif is_child:
            yield batch(call("bash", "child-job", command="printf 'child-output'; sleep 30", background=True))
        else:
            yield batch(call("bash", "root-job", command="printf 'root-output'; sleep 30", background=True),
                        call("subagent", "child", name="worker", description="后台任务所有者", prompt="启动子任务"))

    async with interface(tmp_path, model, permission_mode="danger-full-access") as case:
        app, pipe, controller = case
        await send(app, "启动两所有者任务")
        await reached(lambda: len(controller.state.jobs) >= 2)
        yield case


@asynccontextmanager
async def approvals_case(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    for name in ("one.txt", "two.txt"):
        (workspace / name).write_text("待确认", encoding="utf-8")

    async def model(request):
        if any(item.get("role") == "tool" for item in request["messages"]):
            yield "结算完成"
        else:
            name = "one.txt" if request["messages"][0]["text"] == "第一根确认" else "two.txt"
            yield batch(call("read_file", "read", name=name))

    async with interface(tmp_path, model, caller_overlay=policy()) as (app, pipe, controller):
        await send(app, "第一根确认")
        await reached(lambda: app.pop is not None and app.pop.data.kind == "approval")
        app.close_popup()
        await send(app, "/new")
        await send(app, "第二根确认")
        await reached(lambda: len(controller._pending_approvals) == 2)
        request_id = next(iter(controller.state.approvals))
        await reached(lambda: app.pop is not None and app.pop.data.kind == "approval"
                      and app.pop.data.details["request_id"] == request_id)
        yield app, pipe, controller


@asynccontextmanager
async def tool_case(tmp_path, name="bash", arguments=None):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "read.txt").write_text("文件真实正文", encoding="utf-8")

    async def model(request):
        if not any(item.get("role") == "tool" for item in request["messages"]):
            yield batch(call(name, "detail-tool", **arguments))
        else:
            yield "结果已收到"

    async with interface(tmp_path, model, permission_mode="danger-full-access", approval_policy="never") as case:
        app, pipe, controller = case
        await send(app, "核验实际工具详情")
        await reached(lambda: controller.state.turn_state in {"succeeded", "failed", "cancelled"})
        await app.printer.drain()
        yield case


def usage_response(usage):
    result = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": "真实计量正文"}]}]}
    if usage is not None:
        result["usage"] = usage
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          content="data: " + json.dumps({"type": "response.completed", "response": result}) + "\n\n")


@asynccontextmanager
async def usage_case(tmp_path, usage=None, *, maximum=128000, model="selected-model",
                     provider="第二网关", effort="high", handler=None, **permissions):
    requests = []

    async def respond(request):
        requests.append(request)
        return await handler(request) if handler else usage_response(usage)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        transport = make_transport(client, "https://example.invalid/v1/responses", model,
                                   "PRIVATE_API_MARKER", effort=effort)
        transport.request_options = {"model": model, "provider": provider, "effort": effort, "max_context": maximum}
        async with interface(tmp_path, transport, max_context=maximum, **permissions) as case:
            app, pipe, controller = case
            yield app, pipe, controller, requests


@asynccontextmanager
async def question_case(tmp_path, question):
    outcomes, requests = [], []

    async def model(request):
        requests.append(request)
        results = [item for item in request["messages"] if item.get("role") == "tool"]
        if results:
            outcomes.extend(results)
            yield "已收到你的回答"
        else:
            yield batch(call("ask_user", "ui-ask", questions=[question]))

    async with interface(tmp_path, model) as (app, pipe, controller):
        await send(app, "请向我提问")
        await reached(lambda: any(event["kind"] == "question_requested" for event in controller.state.events))
        requested = next(event for event in controller.state.events if event["kind"] == "question_requested")
        await app.open_popup("ask", requested["request_id"])
        await reached(lambda: app.pop is not None and app.pop.data.kind == "question")
        assert app.pop.question["id"] == question["id"]
        yield app, pipe, controller, requested, outcomes, requests
