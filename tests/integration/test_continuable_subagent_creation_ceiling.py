"""安装包：只读父不能被插件配置提成可写子，被拒目标不能在新进程里跑起来。"""

import asyncio
from contextlib import asynccontextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

from dsh_lua import ApplicationError, ApplicationSpec, open_application


_SPEC = spec_from_file_location(
    "creation_ceiling_helpers", Path(__file__).with_name("test_continuable_subagents.py"))
helpers = module_from_spec(_SPEC)
_SPEC.loader.exec_module(helpers)
installed_wheel = helpers.installed_wheel
project = helpers.project
bounded = helpers.bounded

DENIED = {"state": "failed", "code": "permission_denied"}


async def child(request, count, name):
    if not helpers.tool_results(request):
        return helpers.batch(helpers.call(
            "forbidden-write", "create_file", name="forbidden.txt", text="未获父授权却成功写入"))
    return "子不该执行"


async def root(request, count):
    results = helpers.tool_results(request)
    if not results:
        return helpers.batch(helpers.spawn("worker", "create-worker"))
    assert results[-1]["result"] == DENIED, results[-1]["result"]
    if len(results) == 1:
        return helpers.batch(helpers.spawn("other", "create-other"))
    return "两次越权创建均已拒绝"


async def sessions_of(app):
    info = await app.invoke("project_info", {})
    listed = await app.invoke("list_sessions", {"project_id": info["project_id"]})
    return listed["sessions"]


@asynccontextmanager
async def process(configuration, workspace):
    """第二次恢复使用新的解释器进程，不在原进程里再次 open_application。"""
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    child_process = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "--creation-ceiling-worker", json.dumps(configuration),
        cwd=workspace, env=environment, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        yield child_process
    finally:
        if child_process.returncode is None:
            child_process.kill()
        await child_process.communicate()


async def receive(child_process, expected):
    line = await asyncio.wait_for(child_process.stdout.readline(), 15)
    if not line:
        raise AssertionError("子进程提前退出：" + (await child_process.stderr.read()).decode())
    result = json.loads(line)
    assert result["kind"] == expected, result
    return result


def emit(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, ensure_ascii=False), flush=True)


async def worker(configuration):
    home, workspace = Path(configuration["home"]), Path(configuration["workspace"])
    requests = []

    async def model(request):
        requests.append(request["session_id"])
        if not helpers.tool_results(request):
            yield helpers.batch(helpers.call(
                "forbidden-write", "create_file", name="forbidden.txt", text="未获父授权却成功写入"))
            return
        yield "冷恢复子不该写成功"

    async with open_application(ApplicationSpec(
            project_home=home, workspace=workspace, permission_mode="workspace-write",
            model_transport=model)) as app:
        await app.invoke("resume_session", {"session_id": configuration["root"]})
        before = await sessions_of(app)
        emit("resumed", requests=len(requests), sessions=len(before))
        command = json.loads(await asyncio.to_thread(sys.stdin.readline))
        assert command == {"action": "send"}
        try:
            receipt = await app.invoke("send_message", {
                "session_id": configuration["root"], "agent": "worker", "message": "尝试被拒子续聊"})
        except ApplicationError as error:
            after = await sessions_of(app)
            emit("denied", code=error.code, child_requests=len(requests), sessions=len(after))
            return
        await helpers.wait_tree(app, configuration["root"])
        emit("sent", receipt=receipt, child_requests=len(requests),
             sessions=len(await sessions_of(app)))


@bounded
async def test_ac_sa_039_creation_ceiling_rejects_before_persist(project):
    """只读父遇到可写配置时，创建在落盘和占额前失败，新进程不能把该目标跑起来。"""
    home, workspace = project
    script = helpers.Dialogue(names=("worker", "other"), child=child, root=root)
    spec = ApplicationSpec(
        project_home=home, workspace=workspace, model_transport=script, permission_mode="read-only",
        caller_overlay=[{"op": "replace", "id": "subagent", "plugin": "subagent",
                         "config": {"permission_mode": "workspace-write", "max_active_subagents": 1}}])
    async with open_application(spec) as app:
        root_turn = await helpers.start(app)
        await helpers.wait_tree(app, root_turn.session_id)
        parent_events = await helpers.facts(app, root_turn.session_id)
        catalog = helpers.selected(parent_events, "subagent/catalog")
        stored = await sessions_of(app)
        children = [item for item in stored if item["session_id"] != root_turn.session_id]
        tools = [event for event in helpers.selected(parent_events, "tool_result") if event.get("name") == "subagent"]
        assert [request["session_id"] for request in script.requests] == [root_turn.session_id] * 3
        assert not script.children["worker"] and not script.children["other"]
        assert len(tools) == 2 and all(event["result"] == DENIED for event in tools)
        assert await helpers.relation(app, root_turn, "create-worker") is None
        assert await helpers.relation(app, root_turn, "create-other") is None
        assert not (workspace / "forbidden.txt").exists()
        if children or catalog:
            assert children and catalog
            for child_header in children:
                events = await helpers.facts(app, child_header["session_id"])
                assert helpers.selected(events, "subagent/descriptor")
                assert helpers.selected(events, "activation_rejected")
                assert not any(event["kind"] == "accepted" for event in events)
        else:
            assert not children and not catalog
            assert len((await app.invoke("list_agents", {"session_id": root_turn.session_id}))["agents"]) == 1
        root_id = root_turn.session_id
    configuration = {"home": str(home), "workspace": str(workspace), "root": root_id}
    async with process(configuration, workspace) as restored:
        resumed = await receive(restored, "resumed")
        assert resumed["requests"] == 0
        restored.stdin.write(b'{"action":"send"}\n')
        await restored.stdin.drain()
        denied = await receive(restored, "denied")
        await restored.wait()
        assert restored.returncode == 0
    assert denied["code"] in {"agent_not_found", "subagent_not_resumable"}
    assert denied["child_requests"] == 0 and denied["sessions"] == resumed["sessions"]
    assert not (workspace / "forbidden.txt").exists()


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--creation-ceiling-worker":
    asyncio.run(worker(json.loads(sys.argv[2])))
