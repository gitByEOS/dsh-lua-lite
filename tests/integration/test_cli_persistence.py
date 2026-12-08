"""持久CLI验收使用安装命令、真实管道与独立数据目录。"""

import asyncio
import base64
import hashlib
import json
import os
import shutil
from contextlib import asynccontextmanager
from functools import wraps
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

from dsh_lua import ApplicationSpec, open_application


_cli_helpers_spec = spec_from_file_location("cli_persistence_helpers", Path(__file__).with_name("test_cli.py"))
_cli_helpers = module_from_spec(_cli_helpers_spec)
_cli_helpers_spec.loader.exec_module(_cli_helpers)
complete, endpoint, frames_from, send = (_cli_helpers.complete, _cli_helpers.endpoint,
                                        _cli_helpers.frames_from, _cli_helpers.send)


_IMAGE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/WuoAAAAASUVORK5CYII="
)
_TOKEN = "cli-private-token011"
_PROVIDER_SECRET = "cli-private-provider011"
_CHILD_PROMPT = "子任务原文011：读取child.txt并汇报"
_MODEL_ENV = {"DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_MAX_STEPS",
              "DSH_MAX_PARALLEL_TOOL_CALLS", "DSH_LUA_HOME", "PYTHONPATH"}


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 60))
    return run


@asynccontextmanager
async def command(home, *arguments, env=None):
    executable = os.environ.get("DSH_LUA_EXECUTABLE") or shutil.which("dsh-lua")
    assert executable and Path(executable).is_file(), "请先安装 dsh-lua 发布命令"
    environment = {key: value for key, value in os.environ.items() if key not in _MODEL_ENV}
    process = await asyncio.create_subprocess_exec(
        executable, *arguments, env=environment | {"DSH_LUA_HOME": str(home)} | dict(env or {}),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.communicate()


async def result(home, *arguments, env=None, status=0):
    async with command(home, *arguments, env=env) as process:
        stdout, stderr = await process.communicate()
        assert process.returncode == status, (stdout.decode(), stderr.decode())
    frames = frames_from(stdout)
    assert len(frames) == 1 and frames[0]["kind"] == "result"
    assert not {"turn_id", "trace", "stream_id", "revision"} & frames[0].keys()
    assert _TOKEN.encode() not in stdout + stderr
    assert _PROVIDER_SECRET.encode() not in stdout + stderr
    assert base64.b64encode(_IMAGE) not in stdout
    assert "_private" not in stdout.decode()
    if status == 0:
        assert frames[0]["state"] == "succeeded" and not stderr
    else:
        assert frames[0]["state"] != "succeeded" and stderr
    return frames[0]


def user_text(request):
    content = next(item["content"] for item in request["input"] if item.get("role") == "user")
    return content if isinstance(content, str) else content[0]["text"]


def tool_call(name, call_id, arguments):
    return {"type": "function_call", "name": name, "call_id": call_id,
            "arguments": json.dumps(arguments, ensure_ascii=False)}


async def tree_events(app, project, root):
    events, cursor = [], 0
    while True:
        page = await app.invoke("read_tree_events", {
            "project_id": project, "root_session_id": root, "after_event_id": cursor, "limit": 1000,
        })
        if not page["events"]:
            return events
        events.extend(page["events"])
        cursor = page["next_after_event_id"]


@asynccontextmanager
async def recorded_tree(tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "root.txt").write_text("根工具正文011", encoding="utf-8")
    (workspace / "child.txt").write_text("子工具正文011", encoding="utf-8")
    image = workspace / "reference.png"
    image.write_bytes(_IMAGE)
    requests = []

    async def reply(writer):
        request = requests[-1]
        is_child = user_text(request).split("\n\n", 1)[0] == "代理「lead」发送消息：\n" + _CHILD_PROMPT
        outputs = [item for item in request["input"] if item.get("type") == "function_call_output"]
        if outputs:
            await send(writer, complete("子结果011" if is_child else "根结果011"))
            return
        calls = [tool_call("read_file", "child_read011", {"name": "child.txt"})] if is_child else [
            tool_call("subagent", "root_dispatch011", {
                "name": "cli-child011", "description": "核对子工具事实", "prompt": _CHILD_PROMPT,
            }), tool_call("read_file", "root_read011", {"name": "root.txt"}),
        ]
        reasoning = {"type": "reasoning", "id": "rs_private011", "summary": [],
                     "encrypted_content": _PROVIDER_SECRET}
        await send(writer, complete(output=[reasoning, *calls]))

    async with endpoint(reply) as (url, captured):
        requests = captured
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "回环模型011", "DSH_API_KEY": _TOKEN}
        async with command(home, "run", "--workspace", str(workspace), "--image", str(image),
                           "--format", "jsonl", "--", "根任务原文011", env=gateway) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, (stdout.decode(), stderr.decode())
        frames = frames_from(stdout)
        assert frames[0]["kind"] == "accepted" and frames[-1]["state"] == "succeeded"
        assert _TOKEN.encode() not in stdout + stderr and _PROVIDER_SECRET.encode() not in stdout + stderr
        assert base64.b64encode(_IMAGE) not in stdout
        project, root = frames[0]["project_id"], frames[0]["session_id"]
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            listing = await app.invoke("list_sessions", {"project_id": project})
            children = [header for header in listing["sessions"] if header["parent_session_id"] == root]
            assert len(children) == 1
            child = children[0]["session_id"]
            events = await tree_events(app, project, root)
        count = len(requests)
        yield {"home": home, "workspace": workspace, "project": project, "root": root, "child": child,
               "frames": frames, "listing": listing, "events": events, "requests": requests, "gateway": gateway}
        assert len(requests) == count, "历史和导出不得请求模型"


@bounded
async def test_ac_cl_030(tmp_path):
    async with recorded_tree(tmp_path) as data:
        home, project, root, child = (data[key] for key in ("home", "project", "root", "child"))
        polluted = data["gateway"] | {"MODEL": "模型[0]", "EFFORT": "无效档位", "DSH_API_KEY": "非法\n令牌",
                                         "DSH_BASE_URL": "http://example.invalid", "DSH_MAX_STEPS": "0",
                                         "DSH_MAX_PARALLEL_TOOL_CALLS": "无效"}
        shutil.rmtree(data["workspace"])
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            for environment in ({}, polluted):
                listed = await result(home, "history", "list", "--project", project, "--format", "jsonl", env=environment)
                assert listed["sessions"] == data["listing"]["sessions"]
                for session in (root, child):
                    expected = await app.invoke("read_session", {"project_id": project, "session_id": session})
                    shown = await result(home, "history", "show", "--project", project, "--session", session,
                                         "--format", "jsonl", env=environment)
                    assert shown["header"] == expected["header"] and shown["events"] == expected["events"]
                tree = await result(home, "history", "show", "--project", project, "--session", root,
                                    "--tree", "--format", "jsonl", env=environment)
                assert tree["events"] == data["events"]
        child_header = next(header for header in data["listing"]["sessions"] if header["session_id"] == child)
        assert child_header["prompt"] == _CHILD_PROMPT and child_header["parent_call_id"] == "root_dispatch011"
        events = data["events"]
        assert [event["event_id"] for event in events] == sorted({event["event_id"] for event in events})
        assert {event["session_id"] for event in events} == {root, child}
        for session, call_id, text in ((root, "root_read011", "根工具正文011"), (child, "child_read011", "子工具正文011")):
            facts = [event for event in events if event["session_id"] == session]
            assert any(event["kind"] == "tool_queued" and event["call_id"] == call_id for event in facts)
            tool = next(event for event in facts if event["kind"] == "tool_result" and event["call_id"] == call_id)
            assert tool["result"]["state"] == "succeeded" and tool["result"]["value"]["text"] == text
        initial = [event for event in events if event["kind"] == "inbox" and event["session_id"] == child
                   and event.get("source", {}).get("kind") == "agent-message"]
        assert len(initial) == 1 and initial[0]["text"].split("\n\n", 1)[0] == "代理「lead」发送消息：\n" + _CHILD_PROMPT
        assert "结果和相关证据" in initial[0]["text"]
        assert initial[0]["source"]["sender_session_id"] == root
        assert initial[0]["source"]["target_session_id"] == child
        assert not any(event["kind"] == "input" and event["session_id"] == child for event in events)


@bounded
async def test_ac_cl_031(tmp_path):
    async with recorded_tree(tmp_path) as data:
        home, project, root, child = (data[key] for key in ("home", "project", "root", "child"))
        guard = tmp_path / "worker-guard"
        guard.mkdir()
        marker, loaded = guard / "worker-started", guard / "loaded"
        (guard / "sitecustomize.py").write_text(
            "from pathlib import Path\n"
            f"Path({str(loaded)!r}).touch()\n"
            "from dsh_lua.host.tool_pool import ToolPool\n"
            "async def reject_worker(self):\n"
            f"    Path({str(marker)!r}).touch()\n"
            "    raise RuntimeError('历史查询不得启动工具进程')\n"
            "ToolPool._spawn = reject_worker\n", encoding="utf-8",
        )
        environment = {"PYTHONPATH": str(guard)}
        for session, flags in ((root, ()), (child, ()), (root, ("--tree",))):
            shown = await result(home, "history", "show", "--project", project, "--session", session,
                                 *flags, "--format", "jsonl", env=environment)
            assert shown["events"]
        async with command(home, "history", "list", "--project", project, env=environment) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0 and not stderr
            assert json.loads(stdout)["sessions"] == data["listing"]["sessions"]
        assert loaded.is_file() and not marker.exists()
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            assert await tree_events(app, project, root) == data["events"]


def exported_events(directory, root, child):
    paths = (directory / f"{root}.jsonl", directory / "subagents" / f"{child}.jsonl")
    return sorted([json.loads(line) for path in paths for line in path.read_text(encoding="utf-8").splitlines()],
                  key=lambda event: event["event_id"])


@bounded
async def test_ac_cl_032(tmp_path):
    async with recorded_tree(tmp_path) as data:
        home, project, root, child = (data[key] for key in ("home", "project", "root", "child"))
        exported = await result(home, "export", "--project", project, "--session", root,
                                "--max-bytes", str(8 * 1024 * 1024), "--format", "jsonl")
        directory = Path(exported["path"])
        assert directory.is_dir() and directory.parent == home / "projects" / project / "agent-transcripts" / root
        assert directory.stat().st_mode & 0o077 == 0
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["project_id"] == project and manifest["root_session_id"] == root
        assert manifest["watermark"] == exported["watermark"] == max(event["event_id"] for event in data["events"])
        events = exported_events(directory, root, child)
        assert [{key: value for key, value in event.items() if key not in {"_private", "event_key"}}
                for event in events] == data["events"]
        digest = hashlib.sha256(_IMAGE).hexdigest()
        relative = Path("assets") / "sha256" / digest[:2] / digest
        assert (directory / relative).read_bytes() == _IMAGE
        assert (home / "projects" / project / relative).read_bytes() == _IMAGE
        for entry in manifest["files"]:
            path = directory / entry["path"]
            payload = path.read_bytes()
            assert path.is_relative_to(directory) and len(payload) == entry["size_bytes"]
            assert hashlib.sha256(payload).hexdigest() == entry["sha256"]
        files = {str(path.relative_to(directory)) for path in directory.rglob("*") if path.is_file()}
        assert files == {entry["path"] for entry in manifest["files"]} | {"manifest.json"}
        assert all(_TOKEN.encode() not in path.read_bytes() for path in directory.rglob("*") if path.is_file())


@bounded
async def test_ac_cl_033(tmp_path):
    async with recorded_tree(tmp_path) as data:
        home, project, root = (data[key] for key in ("home", "project", "root"))
        target = home / "projects" / project / "agent-transcripts" / root
        before = set(target.iterdir()) if target.exists() else set()
        failed = await result(home, "export", "--project", project, "--session", root,
                              "--max-bytes", "1", "--format", "jsonl", status=1)
        assert failed["code"] == "export_too_large"
        assert (set(target.iterdir()) if target.exists() else set()) == before
        digest = hashlib.sha256(_IMAGE).hexdigest()
        asset = home / "projects" / project / "assets" / "sha256" / digest[:2] / digest
        asset.write_bytes(b"x" * len(_IMAGE))
        failed = await result(home, "export", "--project", project, "--session", root,
                              "--max-bytes", str(8 * 1024 * 1024), "--format", "jsonl", status=1)
        assert failed["code"] == "asset_integrity_error"
        assert asset.read_bytes() == b"x" * len(_IMAGE)
        assert (set(target.iterdir()) if target.exists() else set()) == before
        asset.write_bytes(_IMAGE)
        # 发布后确认故障在专用存储同步原语注入，不增加产品测试参数。
        guard = tmp_path / "publish-guard"
        guard.mkdir()
        (guard / "sitecustomize.py").write_text(
            "import os\n"
            "from pathlib import Path\n"
            "original_fsync = os.fsync\n"
            f"target = Path({str(target)!r})\n"
            "def fail_published_parent(fd):\n"
            "    status = os.fstat(fd)\n"
            "    if target.exists() and status.st_ino == target.stat().st_ino and any(target.iterdir()):\n"
            "        raise OSError('发布后目录同步故障011')\n"
            "    return original_fsync(fd)\n"
            "os.fsync = fail_published_parent\n", encoding="utf-8",
        )
        failed = await result(home, "export", "--project", project, "--session", root,
                              "--max-bytes", str(8 * 1024 * 1024), "--format", "jsonl",
                              env={"PYTHONPATH": str(guard)}, status=1)
        assert failed["code"] == "storage_result_unknown"
        published = set(target.iterdir()) - before
        assert len(published) == 1
        directory = published.pop()
        assert (directory / "manifest.json").is_file() and Path(failed["path"]) == directory
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            assert await tree_events(app, project, root) == data["events"]


def base_requires_terminal_framework():
    from importlib.metadata import requires
    banned = {"textual", "prompt-toolkit"}
    for spec in requires("dsh-lua") or []:
        requirement, separator, marker = spec.partition(";")
        name = requirement.split("[", 1)[0].strip().split()[0].lower().replace("_", "-")
        for operator in ("=", "<", ">", "!", "~"):
            name = name.split(operator, 1)[0]
        if name not in banned:
            continue
        if separator and 'extra=="tui"' in marker.replace(" ", ""):
            continue
        return True
    return False


@bounded
async def test_ac_cl_001(tmp_path):
    async with recorded_tree(tmp_path) as data:
        assert data["frames"][-1]["state"] == "succeeded"
        assert data["frames"][0]["project_id"] == data["project"]
        assert any(event["kind"] == "terminal" for event in data["events"])
        # 基础安装不要求终端框架。命令进程导入 TUI 渠道或这两个模块才算失败。
        assert not base_requires_terminal_framework()
        guard = tmp_path / "no-tui-import"
        guard.mkdir()
        marker = guard / "tui-imported"
        (guard / "sitecustomize.py").write_text(
            "import sys\nfrom pathlib import Path\nclass DenyTui:\n def find_spec(self,name,*args):\n"
            "  if name.startswith('dsh_lua.channels.tui') or name=='textual' or name.startswith('textual.') or name=='prompt_toolkit' or name.startswith('prompt_toolkit.'):\n"
            f"   Path({str(marker)!r}).touch(); raise RuntimeError('CLI不得导入TUI')\n"
            "sys.meta_path.insert(0,DenyTui())\n", encoding="utf-8")
        async def reply(writer):
            await send(writer, complete("无TUI依赖的真实CLI"))
        async with endpoint(reply) as (url, requests):
            environment = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "无终端模型", "PYTHONPATH": str(guard)}
            async with command(data["home"], "run", "--workspace", str(data["workspace"]), "--format", "jsonl", "--", "不加载TUI", env=environment) as process:
                stdout, stderr = await process.communicate()
                assert process.returncode == 0, stderr.decode()
                assert frames_from(stdout)[-1]["text"] == "无TUI依赖的真实CLI"
        assert len(requests) == 1 and not marker.exists()


@bounded
async def test_ac_cl_002(tmp_path):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir()
    requests = []
    async def reply(writer):
        await send(writer, complete("第一进程已提交" if len(requests) == 1 else "第二进程续轮"))
    async with endpoint(reply) as (url, captured):
        requests = captured
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "跨进程模型"}
        async with command(home, "run", "--workspace", str(workspace), "--format", "jsonl", "--", "原始输入", env=gateway) as first:
            stdout, stderr = await first.communicate()
            assert first.returncode == 0, stderr.decode()
            root = frames_from(stdout)[0]["session_id"]
        async with command(home, "run", "--workspace", str(workspace), "--session", root,
                           "--format", "jsonl", "--", "新进程输入", env=gateway) as second:
            stdout, stderr = await second.communicate()
            assert second.returncode == 0, stderr.decode()
            assert frames_from(stdout)[0]["session_id"] == root
    assert len(requests) == 2
    assert requests[1]["input"] == [{"role": "user", "content": "原始输入"},
        {"role": "assistant", "content": "第一进程已提交"}, {"role": "user", "content": "新进程输入"}]


@bounded
async def test_ac_cl_007(tmp_path):
    async with recorded_tree(tmp_path) as data:
        frames = data["frames"]
        public = [frame["event"] if frame["kind"] == "event"
                  else {key: value for key, value in frame.items() if key != "version"}
                  for frame in frames if frame["kind"] not in ("preview", "result")]
        projected = [{**event, "kind": "turn_accepted"} if event["kind"] == "accepted"
                     and event["turn_id"] != frames[0]["turn_id"] else event for event in data["events"]]
        # 跨生命周期事件也必须排空到真实管道，不能靠历史存在但stdout缺失放行。
        assert public == projected
        assert frames[-1]["kind"] == "result" and frames[-1]["state"] == "succeeded"


@bounded
async def test_ac_cl_011(tmp_path):
    async with recorded_tree(tmp_path) as data:
        calls = [(event["session_id"], event["call_id"]) for event in data["events"] if event["kind"] == "tool_result"]
        assert (data["root"], "root_dispatch011") in calls and (data["root"], "root_read011") in calls
        assert (data["child"], "child_read011") in calls
        receipt = next(event for event in data["events"] if event["kind"] == "tool_result" and event["call_id"] == "root_dispatch011")
        assert receipt["result"] == {"state": "succeeded", "value": {"kind": "activation", "name": "cli-child011"}}
        parent_requests = [request for request in data["requests"] if user_text(request) == "根任务原文011"]
        outputs = [item["call_id"] for item in parent_requests[1]["input"] if item.get("type") == "function_call_output"]
        assert outputs == ["root_dispatch011", "root_read011"]


@bounded
async def test_ac_cl_034(tmp_path):
    async with recorded_tree(tmp_path) as data:
        accepted, final = data["frames"][0], data["frames"][-1]
        assert final["project_id"] == accepted["project_id"] == data["project"]
        assert final["session_id"] == accepted["session_id"] == data["root"]
        listed = await result(data["home"], "history", "list", "--project", final["project_id"], "--format", "jsonl")
        assert listed["project_id"] == final["project_id"]
        assert any(header["session_id"] == final["session_id"] and header["depth"] == 0 for header in listed["sessions"])
        async with open_application(ApplicationSpec(project_home=data["home"], workspace=data["workspace"])) as app:
            info = await app.invoke("project_info", {})
        assert info == {"project_id": data["project"], "workspace_path": str(data["workspace"].resolve())}


@pytest.mark.parametrize("value", [None, "0", "-1", "1.5", "true", "", "非法"])
@bounded
async def test_export_requires_explicit_positive_max_bytes(tmp_path, value):
    flags = () if value is None else ("--max-bytes", value)
    async with command(tmp_path / "home", "export", "--project", "project", "--session", "root",
                       *flags, "--format", "jsonl") as process:
        stdout, stderr = await process.communicate()
        assert process.returncode == 2 and stdout == b"" and stderr
    assert not (tmp_path / "home").exists()


@bounded
async def test_history_rejects_cross_project_and_child_tree(tmp_path):
    async with recorded_tree(tmp_path) as data:
        other = tmp_path / "other-workspace"
        other.mkdir()
        async with open_application(ApplicationSpec(project_home=data["home"], workspace=other)) as app:
            project = (await app.invoke("project_info", {}))["project_id"]
        assert project != data["project"]
        for command_name in ("history", "export"):
            arguments = ("history", "show") if command_name == "history" else ("export", "--max-bytes", "1000000")
            rejected = await result(data["home"], *arguments, "--project", project, "--session", data["root"],
                                    "--format", "jsonl", status=2)
            assert rejected["code"] in {"session_not_found", "session_project_mismatch"}
        rejected = await result(data["home"], "history", "show", "--project", data["project"], "--session", data["child"],
                                "--tree", "--format", "jsonl", status=2)
        assert rejected["code"] == "subagent_not_resumable"
