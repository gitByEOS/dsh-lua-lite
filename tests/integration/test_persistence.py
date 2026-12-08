"""安装包持久化验收：真实进程、真实事务与公开应用入口。"""

import asyncio
import base64
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from functools import wraps
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time

import pytest


PNG_A = b"\x89PNG\r\n\x1a\nfirst-image-IEND\xaeB`\x82"
PNG_B = b"\x89PNG\r\n\x1a\nother-image-IEND\xaeB`\x82"
CHILD_PREFIX = "独立子任务："
ROOT_PROMPT = "保留根派发原文：甲分析图，乙校验文件"
OPTIONS = {"model": "recorded-model", "effort": "high"}
LIMIT = 10000


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 35))
    return run


@pytest.fixture(autouse=True)
def installed_wheel():
    import dsh_lua
    distribution = importlib.metadata.distribution("dsh-lua")
    source = Path(dsh_lua.__file__).resolve()
    assert "site-packages" in source.parts, f"必须安装wheel，当前导入：{source}"
    direct = distribution.read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable"), "禁止editable替代wheel"


@pytest.fixture
def project(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "first.png").write_bytes(PNG_A)
    (workspace / "other.png").write_bytes(PNG_B)
    (workspace / "visible.txt").write_text("真实文件工具结果", encoding="utf-8")
    return tmp_path / "home", workspace


async def reached(event):
    await asyncio.wait_for(event.wait(), 8)


async def thread_reached(event):
    for _ in range(1600):
        if event.is_set():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("未到达实际平台原语屏障")


def spec(home, workspace=None, transport=None, **kwargs):
    from dsh_lua import ApplicationSpec
    return ApplicationSpec(project_home=home, workspace=workspace, model_transport=transport, **kwargs)


def call(call_id, operation="subagent", **arguments):
    if operation == "subagent":
        arguments = {"description": "独立分析并保留来源", "prompt": CHILD_PREFIX + call_id, "name": call_id}
    return {"id": call_id, "name": operation, "arguments": arguments}


def batch(*calls):
    return {"kind": "tool_calls", "calls": list(calls)}


class Model:
    """显式模型替身不代写历史，子代理照常走真实应用和worker。"""

    request_options = OPTIONS

    def __init__(self, *, children=(), images=False, hold=False, tool=False):
        self.names, self.images, self.hold, self.tool = children, images, hold, tool
        self.requests = []
        self.counts = defaultdict(int)
        self.entered = defaultdict(asyncio.Event)
        self.release = asyncio.Event()
        self.entered_root = asyncio.Event()
        self.start_gate = None

    async def __call__(self, request):
        if self.start_gate is not None:
            await self.start_gate.wait()
        self.requests.append(deepcopy(request))
        self.counts[request["session_id"]] += 1
        count = self.counts[request["session_id"]]
        first = request["messages"][0]
        if first.get("source", {}).get("kind") == "agent-message":
            prefix = "代理「lead」发送消息：\n" + CHILD_PREFIX
            assert first["text"].startswith(prefix)
            assert first["source"]["sender_name"] == "lead"
            assert first["source"]["target_session_id"] == request["session_id"]
            name = first["text"].removeprefix(prefix).splitlines()[0]
            self.entered[name].set()
            if self.hold:
                await self.release.wait()
            if count == 1:
                yield batch(call("read-" + name, "read_file", name="visible.txt"))
            else:
                yield "子结果：" + name
            return
        self.entered_root.set()
        if self.names and count == 1:
            yield batch(*(call(name) for name in self.names))
        elif self.images and count == 1:
            yield batch(call("image-a", "read_image", file_path="first.png"),
                        call("image-b", "read_image", file_path="other.png"),
                        call("image-a-again", "read_image", file_path="first.png"))
        elif self.tool and count == 1:
            yield batch(call("read-root", "read_file", name="visible.txt"))
        elif self.hold and not self.names:
            await self.release.wait()
            yield "屏障后的新提交"
        else:
            yield "父接纳通知" if any(item.get("source", {}).get("kind") == "subagent" for item in request["messages"]) else "父原始结果"


async def project_info(app):
    return await app.invoke("project_info", {})


async def history(home, operation, payload):
    from dsh_lua import open_application
    async with open_application(spec(home, profile="history")) as app:
        return await app.invoke(operation, payload)


async def tree_events(home, project_id, root, after=0):
    result, cursor = [], after
    while True:
        page = await history(home, "read_tree_events", {"project_id": project_id,
            "root_session_id": root, "after_event_id": cursor, "limit": LIMIT})
        result.extend(page["events"])
        if not page["events"]:
            return result
        cursor = page["next_after_event_id"]
        assert cursor == page["events"][-1]["event_id"]


async def execute(home, workspace, model=None, *, prompt=ROOT_PROMPT, images=(), **kwargs):
    from dsh_lua import RunInput, open_application
    model = model or Model()
    async with open_application(spec(home, workspace, model, **kwargs)) as app:
        handle = await app.start_turn(RunInput(prompt, images=images))
        frames = [frame async for frame in handle.frames()]
        result = await app.invoke("wait", {"session_id": handle.session_id})
        assert result["state"] == "succeeded"
        info = await project_info(app)
        return {**info, "session_id": handle.session_id, "turn_id": handle.turn_id,
                "frames": frames, "requests": model.requests, "result": result}


def database(home, project_id):
    return Path(home) / "projects" / project_id / "state.sqlite3"


def logical_snapshot(home, project_id):
    """独立只读连接比较已提交原件，不从SQL重做业务投影。"""
    path = database(home, project_id)
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        return {name: connection.execute('SELECT * FROM "' + name.replace('"', '""') + '" ORDER BY rowid').fetchall()
                for (name,) in tables}


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def asset_path(home, project_id, data=PNG_A):
    digest = digest_bytes(data)
    return Path(home) / "projects" / project_id / "assets" / "sha256" / digest[:2] / digest


def public_without_private(events):
    return [{key: value for key, value in event.items() if key not in {"_private", "event_key"}}
            for event in events]


def selected(events, kind):
    return [event for event in events if event["kind"] == kind]


def verify_manifest(path, manifest):
    path = Path(path)
    declared = {entry["path"] for entry in manifest["files"]}
    actual = {str(file.relative_to(path)) for file in path.rglob("*")
              if file.is_file() and file.name != "manifest.json"}
    assert declared == actual
    for entry in manifest["files"]:
        relative = Path(entry["path"])
        assert not relative.is_absolute() and ".." not in relative.parts
        data = (path / relative).read_bytes()
        assert len(data) == entry["size_bytes"] and digest_bytes(data) == entry["sha256"]


def receipts(events):
    return [event for event in selected(events, "tool_result")
            if event.get("name") == "subagent"]


def completion_facts(events, kind):
    if kind == "inbox_claimed":
        return [event for event in selected(events, kind) if event.get("run_ids")]
    return [event for event in selected(events, kind) if event.get("source", {}).get("kind") == "subagent"]


def completion_pair(events, run_id):
    terminal = [event for event in completion_facts(events, "activation_finished") if event["source"]["run_id"] == run_id]
    pending = [event for event in completion_facts(events, "inbox_pending") if event["source"]["run_id"] == run_id]
    assert len(terminal) == len(pending) == 1
    assert terminal[0]["event_id"] < pending[0]["event_id"]
    return terminal[0], pending[0]


def exported(path):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text())
    rows = []
    for file in sorted(path.rglob("*.jsonl")):
        rows.extend(json.loads(line) for line in file.read_text().splitlines() if line)
    return manifest, sorted(rows, key=lambda item: item["event_id"])


def visible_exports(home, project_id):
    directory = Path(home) / "projects" / project_id / "agent-transcripts"
    return sorted(path for path in directory.glob("*/*") if path.is_dir())


async def export(home, project_id, root, max_bytes=10_000_000):
    return await history(home, "export_transcript", {"project_id": project_id,
        "root_session_id": root, "max_bytes": max_bytes})


def deny_execution(monkeypatch):
    from dsh_lua.bootstrap import EmbeddedRuntime
    from dsh_lua.host.tool_process import ToolProcesses
    from dsh_lua.application.turn import TurnDriver
    from dsh_lua.host.tool_pool import ToolPool

    def denied(*args, **kwargs):
        raise AssertionError("只读操作越过执行边界")

    for name in ("__init__", "open", "invoke", "close"):
        monkeypatch.setattr(EmbeddedRuntime, name, denied)
    monkeypatch.setattr(ToolProcesses, "apply", denied)
    monkeypatch.setattr(ToolPool, "_spawn", denied)
    monkeypatch.setattr(TurnDriver, "_open_model", denied)


@contextmanager
def sqlite_probe(callback):
    """只替换平台连接工厂，屏障发生在真实SQLite语句执行后。"""
    original = sqlite3.connect

    class Cursor(sqlite3.Cursor):
        def execute(self, sql, parameters=()):
            result = super().execute(sql, parameters)
            callback(sql, parameters)
            return result

        def executemany(self, sql, parameters):
            for row in parameters:
                self.execute(sql, row)
            return self

    class Connection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            kwargs["factory"] = Cursor
            return super().cursor(*args, **kwargs)

        def execute(self, sql, parameters=()):
            return self.cursor().execute(sql, parameters)

        def executemany(self, sql, parameters):
            return self.cursor().executemany(sql, parameters)

    def connect(*args, **kwargs):
        kwargs["factory"] = Connection
        return original(*args, **kwargs)

    sqlite3.connect = connect
    try:
        yield
    finally:
        sqlite3.connect = original


class Process:
    """临时cwd中的独立解释器；环境中绝不注入源码路径。"""

    def __init__(self, tmp_path, command, **configuration):
        self.cwd = tmp_path / ("process-" + str(time.monotonic_ns()))
        self.cwd.mkdir()
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        self.stderr = (self.cwd / "stderr.log").open("w+")
        self.process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
            "--persistence-worker", json.dumps({"command": command, **configuration})],
            cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.stderr, text=True, bufsize=1)
        self.pending = b""

    def receive(self, expected=None, timeout=12):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.pending:
            ready, _, _ = select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                self.stderr.seek(0)
                raise AssertionError("独立进程超时：" + self.stderr.read())
            data = os.read(self.process.stdout.fileno(), 65536)
            if not data:
                self.stderr.seek(0)
                raise AssertionError("独立进程提前退出：" + self.stderr.read())
            self.pending += data
        line, self.pending = self.pending.split(b"\n", 1)
        message = json.loads(line)
        assert message.get("kind") != "error", message
        if expected:
            assert message["kind"] == expected, message
        return message

    def send(self, value):
        self.process.stdin.write(json.dumps(value) + "\n")
        self.process.stdin.flush()

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=5)
        assert self.process.returncode == -signal.SIGKILL

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=5)
        self.stderr.close()
        self.process.stdin.close()
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def emit(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, ensure_ascii=False), flush=True)


def stop_at_marker(configuration, phase):
    emit("barrier", phase=phase)
    while True:
        time.sleep(1)


async def worker(configuration):
    from dsh_lua import ApplicationError, RunInput, open_application, read_model_request
    from dsh_lua.host.project_store import ProjectStore
    home = Path(configuration["home"])
    workspace = Path(configuration["workspace"]) if configuration.get("workspace") else None
    command = configuration["command"]
    if command == "roundtrip":
        async def deny(*args, **kwargs):
            raise AssertionError("更换配置后重建不得调用模型")
            yield "不可达"
        overlay = [{"op": "remove", "id": "workspace-tools"}]
        async with open_application(spec(home, workspace, deny, caller_overlay=overlay)):
            values = [await read_model_request(home, configuration["project_id"], event_id)
                      for event_id in configuration["event_ids"]]
        emit("value", value=values)
        return
    if command == "info":
        async with open_application(spec(home, workspace, Model())) as app:
            emit("ready")
            assert json.loads(sys.stdin.readline())["action"] == "register"
            emit("info", **await project_info(app))
        return
    if command == "query":
        from dsh_lua.host.tool_process import ToolProcesses
        from dsh_lua.host.tool_pool import ToolPool
        from dsh_lua.application.turn import TurnDriver
        async def deny(*args, **kwargs):
            raise AssertionError("历史查询不应启动worker或模型")
        ToolProcesses.apply = deny
        TurnDriver._open_model = deny
        ToolPool._spawn = deny
        emit("value", value=await history(home, configuration["operation"], configuration["payload"]))
        return
    if command == "rebuild":
        from unittest.mock import patch
        with patch("dsh_lua.bootstrap.EmbeddedRuntime.open", side_effect=AssertionError("重建执行Lua")), \
             patch("dsh_lua.bootstrap.EmbeddedRuntime.invoke", side_effect=AssertionError("重建执行Lua")), \
             patch("dsh_lua.host.tool_process.ToolProcesses.apply", side_effect=AssertionError("重建执行工具")), \
             patch("dsh_lua.application.turn.TurnDriver._open_model", side_effect=AssertionError("重建执行模型")):
            values = [await read_model_request(home, configuration["project_id"], event_id)
                      for event_id in configuration["event_ids"]]
        emit("value", value=values)
        return
    if command == "resume":
        from dsh_lua.host.tool_pool import ToolPool
        from dsh_lua.host.tool_process import ToolProcesses
        async def deny(*args, **kwargs):
            raise AssertionError("恢复不应调用工具")
        async def deny_model(request):
            raise AssertionError("恢复不应调用模型")
            yield "不可达"
        ToolProcesses.apply = deny
        ToolPool._spawn = deny
        async with open_application(spec(home, workspace, deny_model)) as app:
            value = await app.invoke("resume_session", {"session_id": configuration["session_id"]})
            emit("value", value=value)
        return
    if command == "export":
        original = os.rename
        original_replace = os.replace
        def intercept(source, destination, *args, **kwargs):
            if "agent-transcripts" in str(destination) and Path(source).is_dir():
                assert list(Path(source).rglob("*.jsonl")), "导出文件尚未写完"
                stop_at_marker(configuration, "export-before-publish")
            return original(source, destination, *args, **kwargs)
        def replace(source, destination, *args, **kwargs):
            if "agent-transcripts" in str(destination) and Path(source).is_dir():
                stop_at_marker(configuration, "export-before-publish")
            return original_replace(source, destination, *args, **kwargs)
        os.rename, os.replace = intercept, replace
        emit("value", value=await export(home, configuration["project_id"], configuration["session_id"]))
        return
    mode = configuration.get("mode", "normal")
    model = Model(children=tuple(configuration.get("children", ())),
                  hold=mode in ("active", "inside-completion", "after-completion"),
                  tool=configuration.get("tool", False), images=configuration.get("images", False))
    model.start_gate = asyncio.Event()
    if mode in ("after-completion", "after-result"):
        handle_append, atomic_append = ProjectStore.handle, ProjectStore.append_batch

        async def after_commit(events):
            wanted = "activation_finished" if mode == "after-completion" else "tool_result"
            if any(event["kind"] == wanted for event in events):
                emit("barrier", phase=mode)
                await asyncio.Event().wait()

        async def intercepted_handle(self, operation, payload):
            saved = await handle_append(self, operation, payload)
            if operation == "append":
                await after_commit(payload["events"])
            return saved

        async def intercepted_batch(self, events):
            saved = await atomic_append(self, events)
            await after_commit(events)
            return saved

        ProjectStore.handle, ProjectStore.append_batch = intercepted_handle, intercepted_batch
    def probe(sql, parameters):
        if mode != "inside-completion" or not sql.lstrip().upper().startswith("INSERT"):
            return
        if "events" in sql.lower() and any("activation_finished" in str(value) for value in parameters):
            stop_at_marker(configuration, "inside-completion")
    with sqlite_probe(probe):
        async with open_application(spec(home, workspace, model)) as app:
            image_inputs = ()
            if configuration.get("images"):
                from dsh_lua import ImageInput
                image_inputs = tuple(ImageInput(data) for data in (PNG_A, PNG_B, PNG_A))
            handle = await app.start_turn(RunInput(configuration.get("prompt", ROOT_PROMPT), images=image_inputs))
            info = await project_info(app)
            emit("started", **info, session_id=handle.session_id, turn_id=handle.turn_id)
            model.start_gate.set()
            if mode == "active":
                if model.names:
                    await asyncio.gather(*(reached(model.entered[name]) for name in model.names))
                    await handle.result()
                else:
                    await reached(model.entered_root)
                emit("active")
                await asyncio.Event().wait()
            if mode in ("inside-completion", "after-completion"):
                await asyncio.gather(*(reached(model.entered[name]) for name in model.names))
                await handle.result()
                emit("prefix", **info, session_id=handle.session_id)
                assert json.loads(await asyncio.to_thread(sys.stdin.readline))["action"] == "complete"
                model.release.set()
            result = await app.invoke("wait", {"session_id": handle.session_id})
            emit("done", **info, session_id=handle.session_id, turn_id=handle.turn_id,
                 result=result, requests=model.requests)


def process_query(tmp_path, home, operation, payload):
    with Process(tmp_path, "query", home=str(home), operation=operation, payload=payload) as child:
        result = child.receive("value")["value"]
        child.process.wait(timeout=5)
        assert child.process.returncode == 0
        return result


def normal_process(tmp_path, home, workspace, **configuration):
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace) if workspace is not None else None, **configuration) as child:
        child.receive("started")
        result = child.receive("done")
        child.process.wait(timeout=5)
        assert child.process.returncode == 0
        return result


def resume_process(tmp_path, home, workspace, session):
    with Process(tmp_path, "resume", home=str(home), workspace=str(workspace), session_id=session) as child:
        result = child.receive("value")["value"]
        child.process.wait(timeout=5)
        assert child.process.returncode == 0
        return result


def test_ac_ps_001(tmp_path, project):
    home, workspace = project
    alias = tmp_path / "workspace-alias"
    alias.symlink_to(workspace, target_is_directory=True)
    with Process(tmp_path, "info", home=str(home), workspace=str(workspace)) as first, \
         Process(tmp_path, "info", home=str(home), workspace=str(alias)) as second:
        first.receive("ready")
        second.receive("ready")
        first.send({"action": "register"})
        second.send({"action": "register"})
        left, right = first.receive("info"), second.receive("info")
        assert left["project_id"] == right["project_id"]
        assert left["workspace_path"] == right["workspace_path"] == str(workspace.resolve())
        for child in (first, second):
            child.process.wait(timeout=5)
            assert child.process.returncode == 0
    published = [path for path in (home / "projects").iterdir() if path.is_dir() and not path.name.startswith(".")]
    assert [path.name for path in published] == [left["project_id"]]


@bounded
async def test_ac_ps_002(tmp_path, project):
    home, workspace = project
    other = tmp_path / "another-workspace"
    other.mkdir()
    first = await execute(home, workspace, prompt="项目甲原文")
    second = await execute(home, other, prompt="项目乙原文")
    assert first["project_id"] != second["project_id"]
    for own, foreign in ((first, second), (second, first)):
        listed = await history(home, "list_sessions", {"project_id": own["project_id"]})
        ids = {item["session_id"] for item in listed["sessions"]}
        assert own["session_id"] in ids and foreign["session_id"] not in ids


@bounded
async def test_ac_ps_003(tmp_path, project):
    from dsh_lua import ApplicationError, RunInput, open_application
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), mode="active") as first:
        started = first.receive("started")
        first.receive("active")
        before = logical_snapshot(home, started["project_id"])
        async with open_application(spec(home, workspace, Model())) as app:
            with pytest.raises(ApplicationError) as raised:
                await app.start_turn(RunInput("第二宿主不得写入"))
            assert raised.value.code == "project_in_use"
        assert logical_snapshot(home, started["project_id"]) == before
        first.kill()


@bounded
async def test_ac_ps_006(project, monkeypatch):
    from dsh_lua import RunInput, open_application
    from dsh_lua.host.project_store import ProjectStore
    home, workspace = project
    model = Model(hold=True)
    queried, release = asyncio.Event(), asyncio.Event()
    query = ProjectStore.query
    is_armed = False

    async def intercept(self, operation, payload):
        nonlocal is_armed
        value = await query(self, operation, payload)
        if is_armed and operation == "read_events" and not value["events"]:
            is_armed = False
            queried.set()
            await release.wait()
        return value

    monkeypatch.setattr(ProjectStore, "query", intercept)
    async with open_application(spec(home, workspace, model)) as app:
        handle = await app.start_turn(RunInput("追读交接屏障"))
        await reached(model.entered_root)
        info = await project_info(app)
        prefix = await history(home, "read_events", {"project_id": info["project_id"],
            "session_id": handle.session_id, "after_seq": 0, "limit": LIMIT})
        after = prefix["next_after_seq"]
        is_armed = True
        following = asyncio.create_task(app.invoke("follow_events", {"session_id": handle.session_id,
            "after_seq": after, "limit": LIMIT}))
        try:
            await reached(queried)
            model.release.set()
            await handle.result()
        finally:
            release.set()
            model.release.set()
        page = await asyncio.wait_for(following, 5)
        historical = await history(home, "read_events", {"project_id": info["project_id"],
            "session_id": handle.session_id, "after_seq": after, "limit": LIMIT})
        remaining = await history(home, "read_events", {"project_id": info["project_id"],
            "session_id": handle.session_id, "after_seq": page["next_after_seq"], "limit": LIMIT})
        delivered = page["events"] + remaining["events"]
        assert delivered == historical["events"]
        assert len({event["seq"] for event in delivered}) == len(delivered) > 0
        assert [event["seq"] for event in delivered] == list(range(after + 1, after + 1 + len(delivered)))


@bounded
async def test_ac_ps_007(project):
    from dsh_lua import RunInput, open_application
    home, workspace = project
    model = Model(children=("worker-a",), hold=True)
    async with open_application(spec(home, workspace, model)) as app:
        root = await app.start_turn(RunInput(ROOT_PROMPT))
        await reached(model.entered["worker-a"])
        await root.result()
        info = await project_info(app)
        prefix = await tree_events(home, info["project_id"], root.session_id)
        cursor = prefix[-1]["event_id"]
        unrelated = await app.start_turn(RunInput("无关树"))
        await unrelated.result()
        unrelated_events = await tree_events(home, info["project_id"], unrelated.session_id)
        assert unrelated_events[-1]["event_id"] > cursor
        following = asyncio.create_task(app.invoke("follow_tree_events", {"root_session_id": root.session_id,
            "after_event_id": cursor, "limit": LIMIT}))
        model.release.set()
        await app.invoke("wait", {"session_id": root.session_id})
        page = await asyncio.wait_for(following, 5)
        expected = await tree_events(home, info["project_id"], root.session_id, cursor)
        remaining = await tree_events(home, info["project_id"], root.session_id, page["next_after_event_id"])
        assert page["events"] + remaining == expected
        ids = [item["event_id"] for item in expected]
        assert ids and len(ids) == len(set(ids))
        assert min(ids) > max(item["event_id"] for item in unrelated_events)
        assert all(item["root_session_id"] == root.session_id for item in expected)


@bounded
async def test_ac_ps_008(tmp_path, project):
    home, workspace = project
    result = normal_process(tmp_path, home, workspace, images=True)
    page = process_query(tmp_path, home, "read_tree_events", {"project_id": result["project_id"],
        "root_session_id": result["session_id"], "after_event_id": 0, "limit": LIMIT})
    request = selected(page["events"], "model_input")[0]
    with Process(tmp_path, "rebuild", home=str(home), project_id=result["project_id"],
                 event_ids=[request["event_id"]]) as child:
        rebuilt = child.receive("value")["value"][0]
        child.process.wait(timeout=5)
        assert child.process.returncode == 0
    value = rebuilt["request"]["messages"][0]["images"][0]
    assert base64.b64decode(value["data"], validate=True) == PNG_A
    assert value["sha256"] == digest_bytes(PNG_A) and value["size_bytes"] == len(PNG_A)


@bounded
async def test_ac_ps_009(project, monkeypatch):
    from dsh_lua import ApplicationError, ImageInput
    home, workspace = project
    original_link = os.link
    attempted = []

    def fail(source, destination, *args, **kwargs):
        if "assets" in Path(destination).parts:
            attempted.append(str(destination))
            raise OSError("测试侧对象发布故障")
        return original_link(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(ApplicationError):
        await execute(home, workspace, images=(ImageInput(PNG_A),))
    assert attempted, "未注入真实不可变对象发布"
    for path in (home / "projects").glob("*/state.sqlite3"):
        snapshot = logical_snapshot(home, path.parent.name)
        assert digest_bytes(PNG_A) not in repr(snapshot)
        listed = await history(home, "list_sessions", {"project_id": path.parent.name})
        for header in listed["sessions"]:
            events = await tree_events(home, path.parent.name, header["root_session_id"])
            assert digest_bytes(PNG_A) not in json.dumps(events)


@bounded
async def test_ac_ps_010(project):
    from dsh_lua import ApplicationError, ImageInput, read_model_request
    home, workspace = project
    result = await execute(home, workspace, images=(ImageInput(PNG_A),))
    events = await tree_events(home, result["project_id"], result["session_id"])
    request_id = selected(events, "model_input")[0]["event_id"]
    path = asset_path(home, result["project_id"])
    path.write_bytes(b"!" * len(PNG_A))
    with pytest.raises(ApplicationError) as raised:
        await read_model_request(home, result["project_id"], request_id)
    assert raised.value.code == "asset_integrity_error"
    assert digest_bytes(PNG_A) in json.dumps(raised.value.details)


@bounded
async def test_ac_ps_011(project):
    from dsh_lua import ImageInput, RunInput, open_application
    home, workspace = project
    model = Model(children=("worker-a",), hold=True)
    entered, release = threading.Event(), threading.Event()
    is_armed = False

    def probe(sql, parameters):
        nonlocal is_armed
        if is_armed and sql.lstrip().upper().startswith("SELECT") and "events" in sql.lower():
            is_armed = False
            entered.set()
            assert release.wait(8), "导出快照未获释放"

    async with open_application(spec(home, workspace, model)) as app:
        root = await app.start_turn(RunInput(ROOT_PROMPT, images=(ImageInput(PNG_A),)))
        await reached(model.entered["worker-a"])
        await root.result()
        info = await project_info(app)
        before = await tree_events(home, info["project_id"], root.session_id)
        try:
            with sqlite_probe(probe):
                is_armed = True
                pending = asyncio.create_task(export(home, info["project_id"], root.session_id))
                await thread_reached(entered)
                model.release.set()
                await app.invoke("wait", {"session_id": root.session_id})
                release.set()
                result = await pending
        finally:
            model.release.set()
            release.set()
        after = await tree_events(home, info["project_id"], root.session_id)
        assert after[-1]["event_id"] > before[-1]["event_id"]
        manifest, rows = exported(result["path"])
        verify_manifest(result["path"], manifest)
        watermark = result["watermark"]
        assert manifest["watermark"] == watermark
        expected = [item for item in after if item["event_id"] <= watermark]
        assert public_without_private(rows) == expected
        assert watermark == before[-1]["event_id"]
        objects = list((Path(result["path"]) / "assets" / "sha256").glob("*/*"))
        assert {path.name for path in objects} == {digest_bytes(PNG_A)}
        for path in objects:
            assert digest_bytes(path.read_bytes()) == path.name
        assert any(item["session_id"] != root.session_id for item in rows)


def test_ac_ps_012(tmp_path, project):
    home, workspace = project
    result = normal_process(tmp_path, home, workspace, children=["worker-a"])
    before = visible_exports(home, result["project_id"])
    with Process(tmp_path, "export", home=str(home), project_id=result["project_id"], session_id=result["session_id"]) as child:
        assert child.receive("barrier")["phase"] == "export-before-publish"
        child.kill()
    assert visible_exports(home, result["project_id"]) == before


@bounded
async def test_ac_ps_013(project, monkeypatch):
    from dsh_lua import ImageInput, open_application, read_model_request
    home, workspace = project
    model = Model(images=True)
    result = await execute(home, workspace, model, images=(ImageInput(PNG_A), ImageInput(PNG_B)))
    events = await tree_events(home, result["project_id"], result["session_id"])
    replacement = Model()
    replacement.request_options = {"model": "changed", "effort": "low"}
    overlay = [{"op": "remove", "id": "workspace-tools"}]
    async with open_application(spec(home, workspace, replacement, max_steps=1, caller_overlay=overlay)):
        with monkeypatch.context() as execution_guard:
            deny_execution(execution_guard)
            saved = [await read_model_request(home, result["project_id"], event["event_id"])
                     for event in selected(events, "model_input")]
    assert [item["request"] for item in saved] == model.requests
    assert saved and all(item["options"] == OPTIONS for item in saved)
    assert replacement.requests == []
    assert saved[0]["request"]["tools"]
    assert saved[0]["request"]["messages"][0]["images"][0]["data"] == base64.b64encode(PNG_A).decode()


@bounded
async def test_ac_ps_014(project, monkeypatch):
    from dsh_lua import read_model_request
    home, workspace = project
    model = Model(tool=True)
    result = await execute(home, workspace, model)
    events = await tree_events(home, result["project_id"], result["session_id"])
    requests = selected(events, "model_input")
    assert len(requests) == len(model.requests) >= 2
    deny_execution(monkeypatch)
    rebuilt = [await read_model_request(home, result["project_id"], event["event_id"]) for event in requests]
    assert [item["request"] for item in rebuilt] == model.requests


def test_ac_ps_015(tmp_path, project):
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), children=["worker-a"], mode="active") as child:
        root = child.receive("started")
        child.receive("active")
        child.kill()
    before = logical_snapshot(home, root["project_id"])
    resume_process(tmp_path, home, workspace, root["session_id"])
    once = logical_snapshot(home, root["project_id"])
    assert once != before, "未闭合委派必须真实结算"
    resume_process(tmp_path, home, workspace, root["session_id"])
    assert logical_snapshot(home, root["project_id"]) == once


@bounded
async def test_ac_ps_016(tmp_path, project):
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), children=["worker-a"], mode="inside-completion") as child:
        root = child.receive("started")
        child.receive("prefix")
        prefix = await tree_events(home, root["project_id"], root["session_id"])
        original = receipts(prefix)
        assert len(original) == 1 and selected(prefix, "activation_created")
        child.send({"action": "complete"})
        barrier = child.receive("barrier")
        assert barrier["phase"] == "inside-completion"
        uncommitted = await tree_events(home, root["project_id"], root["session_id"])
        assert receipts(uncommitted) == original
        assert completion_facts(uncommitted, "activation_finished") == completion_facts(uncommitted, "inbox_pending") == []
        child.kill()
    after = await tree_events(home, root["project_id"], root["session_id"])
    assert receipts(after) == original
    assert completion_facts(after, "activation_finished") == completion_facts(after, "inbox_pending") == []


@bounded
async def test_ac_ps_017(project):
    from dsh_lua import RunInput, open_application
    home, workspace = project
    model = Model(children=("worker-a", "worker-b"), hold=True)
    async with open_application(spec(home, workspace, model)) as app:
        root = await app.start_turn(RunInput(ROOT_PROMPT))
        await asyncio.gather(*(reached(model.entered[name]) for name in model.names))
        await root.result()
        info = await project_info(app)
        before = await tree_events(home, info["project_id"], root.session_id)
        original = receipts(before)
        assert len(original) == 2
        relations = [await app.invoke("get_delegation", {"parent_session_id": root.session_id,
            "parent_turn_id": root.turn_id, "call_id": name}) for name in model.names]
        model.release.set()
        await app.invoke("wait", {"session_id": root.session_id})
        events = await tree_events(home, info["project_id"], root.session_id)
        assert receipts(events) == original
        for relation in relations:
            terminal, pending = completion_pair(events, relation["run_id"])
            assert terminal["session_id"] == relation["child_session_id"]
            assert pending["session_id"] == root.session_id
            assert pending["source"]["call_id"] == relation["call_id"]
            assert pending["source"]["parent_turn_id"] == root.turn_id


@bounded
async def test_ac_ps_018(tmp_path, project):
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), children=["worker-a"], mode="after-completion") as child:
        root = child.receive("started")
        child.receive("prefix")
        prefix = await tree_events(home, root["project_id"], root["session_id"])
        original = receipts(prefix)
        assert len(original) == 1
        child.send({"action": "complete"})
        assert child.receive("barrier")["phase"] == "after-completion"
        before = await tree_events(home, root["project_id"], root["session_id"])
        created = selected(before, "activation_created")
        assert len(created) == 1
        completion_pair(before, created[0]["source"]["run_id"])
        assert completion_facts(before, "inbox_claimed") == []
        assert receipts(before) == original
        child.kill()
    resume_process(tmp_path, home, workspace, root["session_id"])
    once = await tree_events(home, root["project_id"], root["session_id"])
    resume_process(tmp_path, home, workspace, root["session_id"])
    twice = await tree_events(home, root["project_id"], root["session_id"])
    assert once == twice and receipts(twice) == original
    assert len(selected(twice, "model_input")) == len(selected(before, "model_input"))
    completion_pair(twice, created[0]["source"]["run_id"])


def test_ac_ps_019(tmp_path, project):
    home, workspace = project
    root = normal_process(tmp_path, home, workspace, children=["worker-a", "worker-b"])
    listing = process_query(tmp_path, home, "list_sessions", {"project_id": root["project_id"]})
    headers = [item for item in listing["sessions"] if item["root_session_id"] == root["session_id"]]
    assert len(headers) == 3
    parent = process_query(tmp_path, home, "read_session", {"project_id": root["project_id"], "session_id": root["session_id"]})
    assert any(event.get("text") == ROOT_PROMPT for event in parent["events"])
    children = [item for item in headers if item["depth"] == 1]
    assert {item["name"] for item in children} == {"worker-a", "worker-b"}
    assert len({item["run_id"] for item in children}) == 2
    for header in children:
        assert header["prompt"] == CHILD_PREFIX + header["name"]
        assert header["parent_session_id"] == root["session_id"]
        assert header["parent_turn_id"] == root["turn_id"]
        assert header["parent_call_id"] == header["name"]
        child = process_query(tmp_path, home, "read_session", {"project_id": root["project_id"], "session_id": header["session_id"]})
        initial = [event for event in selected(child["events"], "inbox")
                   if event.get("source", {}).get("kind") == "agent-message"]
        assert len(initial) == 1
        assert initial[0]["text"].split("\n\n", 1)[0] == "代理「lead」发送消息：\n" + header["prompt"]
        assert "结果和相关证据" in initial[0]["text"]
        assert initial[0]["source"]["sender_session_id"] == root["session_id"]
        assert initial[0]["source"]["target_session_id"] == header["session_id"]
        assert not selected(child["events"], "input")
        results = selected(child["events"], "tool_result")
        assert len(results) == 1 and results[0]["call_id"] == "read-" + header["name"]
        assert results[0]["result"]["state"] == "succeeded"
        assert any("子结果：" + header["name"] == event.get("text") for event in child["events"])
        assert all("_private" not in event for event in child["events"])
        completion_pair(parent["events"] + child["events"], header["run_id"])


@bounded
async def test_ac_ps_020(tmp_path, project):
    from dsh_lua import ApplicationError
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), mode="active") as child:
        root = child.receive("started")
        child.receive("active")
        before = logical_snapshot(home, root["project_id"])
        committed = process_query(tmp_path, home, "read_session", {"project_id": root["project_id"], "session_id": root["session_id"]})
        assert committed["events"] and selected(committed["events"], "terminal") == []
        assert logical_snapshot(home, root["project_id"]) == before
        child.kill()
    workspace.rename(tmp_path / "workspace-moved")
    again = process_query(tmp_path, home, "read_session", {"project_id": root["project_id"], "session_id": root["session_id"]})
    assert again == committed
    assert logical_snapshot(home, root["project_id"]) == before
    directories = sorted(path.name for path in (home / "projects").iterdir())
    with pytest.raises(ApplicationError):
        await history(home, "list_sessions", {"project_id": "unregistered-project"})
    assert sorted(path.name for path in (home / "projects").iterdir()) == directories


@pytest.mark.parametrize("boundary", ["model", "tool"])
@bounded
async def test_ac_ps_021(project, monkeypatch, boundary):
    from dsh_lua import ApplicationError, RunInput, open_application
    from dsh_lua.host.project_store import ProjectStore
    from dsh_lua.host.tool_process import ToolProcesses
    home, workspace = project
    model, executed = Model(tool=boundary == "tool"), []
    handle_operation, flush, apply = ProjectStore.handle, ProjectStore.flush, ToolProcesses.apply
    is_armed = False
    accepted = []

    async def accept(self, operation, payload):
        nonlocal is_armed
        result = await handle_operation(self, operation, payload)
        wanted = "model_input" if boundary == "model" else "tool_started"
        if operation == "append" and any(event["kind"] == wanted for event in payload["events"]):
            is_armed = True
            accepted.extend(result)
        return result

    async def fail(self):
        if is_armed:
            raise ApplicationError("storage_error")
        return await flush(self)

    async def track(self, operation, arguments):
        executed.append(operation)
        return await apply(self, operation, arguments)

    monkeypatch.setattr(ProjectStore, "handle", accept)
    monkeypatch.setattr(ProjectStore, "flush", fail)
    monkeypatch.setattr(ToolProcesses, "apply", track)
    async with open_application(spec(home, workspace, model)) as app:
        try:
            handle = await app.start_turn(RunInput("耐久屏障失败不得外发"))
            result = await handle.result()
            assert result["state"] == "failed"
        except ApplicationError as error:
            assert error.code.startswith("storage")
    assert accepted, "未经过append接纳后的flush边界"
    if boundary == "model":
        assert model.requests == []
    else:
        assert len(model.requests) == 1
    assert executed == []


@bounded
async def test_ac_ps_022(tmp_path, project):
    home, workspace = project
    with Process(tmp_path, "execute", home=str(home), workspace=str(workspace), tool=True, mode="after-result") as child:
        root = child.receive("started")
        assert child.receive("barrier")["phase"] == "after-result"
        committed = await tree_events(home, root["project_id"], root["session_id"])
        results = selected(committed, "tool_result")
        assert len(results) == 1 and results[0]["result"]["state"] == "succeeded"
        cursor = results[0]["event_id"] - 1
        child.kill()
    snapshot = logical_snapshot(home, root["project_id"])
    first = await tree_events(home, root["project_id"], root["session_id"], cursor)
    second = await tree_events(home, root["project_id"], root["session_id"], cursor)
    assert first == second and selected(first, "tool_result") == results
    assert len({event["event_id"] for event in first}) == len(first)
    assert logical_snapshot(home, root["project_id"]) == snapshot


@bounded
async def test_ac_ps_023(tmp_path, project):
    from dsh_lua import RunInput, open_application
    home, workspace = project
    # 同一执行宿主创建两棵真实树后SIGKILL，不用SQL伪造待恢复历史
    script = """
from dsh_lua import RunInput, open_application
async def two(c):
    home, workspace = Path(c['home']), Path(c['workspace'])
    model = Model(children=('worker-a',), hold=True)
    async with open_application(spec(home, workspace, model)) as app:
        roots = []
        for name, prompt in (('worker-a', '根A'), ('worker-b', '根B')):
            model.names = (name,)
            root = await app.start_turn(RunInput(prompt))
            await root.result()
            await reached(model.entered[name])
            roots.append(root.session_id)
        emit('two', **await project_info(app), roots=roots)
        await asyncio.Event().wait()
asyncio.run(two(configuration))
"""
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    code = "import runpy,json,sys; namespace=runpy.run_path(sys.argv[1]); globals().update(namespace); configuration=json.loads(sys.argv[2]); " + "exec(" + repr(script) + ")"
    cwd = tmp_path / "two-process"
    cwd.mkdir()
    child = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).resolve()),
        json.dumps({"home": str(home), "workspace": str(workspace)})], cwd=cwd, env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([child.stdout], [], [], 12)[0]
        line = child.stdout.readline()
        assert line, child.stderr.read()
        root = json.loads(line)
        assert root["kind"] == "two"
        child.kill()
        child.wait(timeout=5)
        assert child.returncode == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
    first, other = root["roots"]
    before_a = await tree_events(home, root["project_id"], first)
    before_b = await tree_events(home, root["project_id"], other)
    assert selected(before_a, "activation_created") and selected(before_b, "activation_created")
    resume_process(tmp_path, home, workspace, first)
    once = await tree_events(home, root["project_id"], first)
    assert once != before_a
    assert await tree_events(home, root["project_id"], other) == before_b
    assert len(selected(once, "model_input")) == len(selected(before_a, "model_input"))
    resume_process(tmp_path, home, workspace, first)
    assert await tree_events(home, root["project_id"], first) == once


def test_ac_ps_024(tmp_path, project):
    home, workspace = project
    first = normal_process(tmp_path, home, None, prompt="无工作区纯模型")
    second = normal_process(tmp_path, home, None, prompt="另一cwd纯模型")
    foreign = normal_process(tmp_path, tmp_path / "other-home", None, prompt="另一home")
    bound = normal_process(tmp_path, home, workspace, prompt="真实工作区")
    assert first["workspace_path"] is second["workspace_path"] is None
    assert first["project_id"] == second["project_id"]
    assert len({first["project_id"], foreign["project_id"], bound["project_id"]}) == 3
    listing = process_query(tmp_path, home, "list_sessions", {"project_id": first["project_id"]})
    assert {item["session_id"] for item in listing["sessions"]} == {first["session_id"], second["session_id"]}
    tools = first["requests"][0]["tools"]
    names = {item["name"] for item in tools}
    assert not names.intersection({"read_file", "read_image", "create_file", "edit_file", "preview_text"})


def test_ac_ps_025(tmp_path, project):
    home, workspace = project
    root = normal_process(tmp_path, home, workspace, images=True)
    page = process_query(tmp_path, home, "read_tree_events", {"project_id": root["project_id"],
        "root_session_id": root["session_id"], "after_event_id": 0, "limit": LIMIT})
    events = page["events"]
    request_ids = [event["event_id"] for event in selected(events, "model_input")]
    assert len(request_ids) == len(root["requests"]) == 2
    with Process(tmp_path, "roundtrip", home=str(home), workspace=str(workspace), project_id=root["project_id"], event_ids=request_ids) as child:
        rebuilt = child.receive("value")["value"]
        child.process.wait(timeout=5)
        assert child.process.returncode == 0
    assert [value["request"] for value in rebuilt] == root["requests"]
    assert all(value["options"] == OPTIONS for value in rebuilt)
    expected = [digest_bytes(data) for data in (PNG_A, PNG_B, PNG_A)]
    first = rebuilt[0]["request"]["messages"][0]["images"]
    assert [image["sha256"] for image in first] == expected
    tool_messages = [item for item in rebuilt[-1]["request"]["messages"] if item["role"] == "tool"]
    pictures = [image for message in tool_messages for image in message.get("images", [])]
    assert [image["sha256"] for image in pictures] == expected
    assert [base64.b64decode(image["data"], validate=True) for image in pictures] == [PNG_A, PNG_B, PNG_A]
    public = json.dumps(events)
    assert '"data"' not in public and '"_private"' not in public
    for data in (PNG_A, PNG_B):
        assert base64.b64encode(data).decode() not in public
    assert len(list((home / "projects" / root["project_id"] / "assets" / "sha256").glob("*/*"))) == 2


@pytest.mark.parametrize("failure", ["limit", "missing", "corrupt"])
@bounded
async def test_ac_ps_026(project, failure):
    from dsh_lua import ApplicationError, ImageInput
    home, workspace = project
    picture = PNG_A[:8] + b"x" * 200_000 + PNG_A[-8:]
    root = await execute(home, workspace, images=(ImageInput(picture),))
    before = logical_snapshot(home, root["project_id"])
    path = asset_path(home, root["project_id"], picture)
    if failure == "missing":
        path.unlink()
    elif failure == "corrupt":
        path.write_bytes(b"!" * len(picture))
    with pytest.raises(ApplicationError) as raised:
        await export(home, root["project_id"], root["session_id"], 100_000 if failure == "limit" else 10_000_000)
    expected = {"limit": "export_too_large", "missing": "asset_not_found", "corrupt": "asset_integrity_error"}
    assert raised.value.code == expected[failure]
    assert visible_exports(home, root["project_id"]) == []
    assert logical_snapshot(home, root["project_id"]) == before


@bounded
async def test_ac_ps_027(project, monkeypatch):
    from dsh_lua import ApplicationError
    home, workspace = project
    root = await execute(home, workspace)
    rename, replace, fsync = os.rename, os.replace, os.fsync
    published = []

    def publish(original, source, destination, *args, **kwargs):
        value = original(source, destination, *args, **kwargs)
        if "agent-transcripts" in Path(destination).parts and Path(destination).is_dir():
            published.append(Path(destination))
        return value

    def sync(descriptor):
        if published and stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError("测试侧最终父目录同步失败")
        return fsync(descriptor)

    monkeypatch.setattr(os, "rename", lambda *args, **kwargs: publish(rename, *args, **kwargs))
    monkeypatch.setattr(os, "replace", lambda *args, **kwargs: publish(replace, *args, **kwargs))
    monkeypatch.setattr(os, "fsync", sync)
    with pytest.raises(ApplicationError) as raised:
        await export(home, root["project_id"], root["session_id"])
    assert raised.value.code == "storage_result_unknown"
    assert len(published) == 1 and visible_exports(home, root["project_id"]) == published
    assert str(published[0]) in json.dumps(raised.value.details)
    manifest, rows = exported(published[0])
    verify_manifest(published[0], manifest)
    assert rows and rows[-1]["event_id"] <= manifest["watermark"]


@bounded
async def test_ac_ps_028(project, monkeypatch):
    from dsh_lua import ApplicationError, RunInput, open_application
    from dsh_lua.application.turn import TurnDriver
    home, workspace = project
    original_publish = TurnDriver.publish
    accepted, published = [], []
    gate, release = threading.Event(), threading.Event()

    def fail(sql, parameters):
        is_insert = sql.lstrip().upper().startswith("INSERT") and "events" in sql.lower()
        if is_insert and any('"model_input"' in str(value) for value in parameters):
            accepted.append(tuple(parameters))
            gate.set()
            assert release.wait(8), "事务提交故障屏障未获释放"
            raise sqlite3.OperationalError("测试侧事件写入后、提交前失败")

    def observe(self, frame):
        published.append(deepcopy(frame))
        return original_publish(self, frame)

    monkeypatch.setattr(TurnDriver, "publish", observe)
    model = Model()
    with sqlite_probe(fail):
        async with open_application(spec(home, workspace, model)) as app:
            info = await project_info(app)
            try:
                handle = await app.start_turn(RunInput("未提交事实不得输出"))
                await thread_reached(gate)
                before = await tree_events(home, info["project_id"], handle.session_id)
                release.set()
                try:
                    result = await handle.result()
                    assert result["state"] == "failed"
                except ApplicationError as error:
                    assert error.code.startswith("storage")
                frames = [frame async for frame in handle.frames()]
                events = await tree_events(home, info["project_id"], handle.session_id)
            finally:
                release.set()
    assert accepted and selected(before, "model_input") == selected(events, "model_input") == []
    assert model.requests == []
    persistent_ids = {event["event_id"] for event in events}
    for frame in published + frames:
        if frame["kind"] != "preview" and "event_id" in frame:
            assert frame["event_id"] in persistent_ids
        records = frame.get("trace", {}).get("records", [])
        assert all(record["kind"] != "model_input" for record in records)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--persistence-worker":
    try:
        asyncio.run(worker(json.loads(sys.argv[2])))
    except BaseException as error:
        emit("error", code=getattr(error, "code", type(error).__name__), details=str(error))
        raise
