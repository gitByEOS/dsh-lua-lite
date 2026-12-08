"""安装版 TUI 装配文件与规划回执。真实 PTY、假模型，不进常规门禁。"""

import asyncio
import codecs
from contextlib import asynccontextmanager
import errno
from functools import wraps
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import pty
import re
import sqlite3
import struct
import termios
import fcntl

import pytest
import pyte


_CLI = spec_from_file_location("planning_gateway", Path(__file__).parents[1] / "integration" / "test_cli.py")
helpers = module_from_spec(_CLI)
_CLI.loader.exec_module(helpers)
send, complete = helpers.send, helpers.complete

_INVALID = "装配文件必须是有效的 JSON 覆盖配置，且不超过 1 MiB"
_HISTORY = "只读历史不加载装配文件"
_PLANNING = "规划回执独有正文"
_PLANNING_MARKS = ("工具 todo_write：完成", "工具 create_goal：完成", "工具 get_goal：完成")
_TEAM_MARKS = (
    "工具 team_task_create：完成", "工具 team_task_get：完成",
    "工具 team_task_list：完成", "工具 team_task_update：完成",
)
_TEAM = {"team_task_create", "team_task_get", "team_task_list", "team_task_update"}
_EMPTY_TASKS = "没有本进程的活任务；历史记录不代表仍在运行"
_SCHEMA_BANNED = {"mode", "defaultEnabled", "team/mode"}


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 60))
    return run


def tool_call(name, call_id, arguments):
    return {"type": "function_call", "name": name, "call_id": call_id,
            "arguments": json.dumps(arguments, ensure_ascii=False)}


def tool_names(request):
    return {item["name"] for item in request.get("tools") or []}


def schema_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        found.update(value)
        for item in value.values():
            schema_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            schema_keys(item, found)
    return found


def screen_text(view):
    return view.visible + "\n" + view.history


def popup_from(view, title):
    lines = view.visible.splitlines()
    start = next(index for index, line in enumerate(lines) if title in line)
    return "\n".join(lines[start:])


def team_file(path, is_enabled=True):
    path.write_text(json.dumps({"caller_overlay": [{
        "op": "replace", "id": "agent-team", "plugin": "agent-team",
        "config": {"defaultEnabled": is_enabled},
    }]}), encoding="utf-8")


def plain_file(path):
    path.write_text(json.dumps({"user_overlay": [], "caller_overlay": []}), encoding="utf-8")


def deny_channel(directory, marker, banned, message):
    directory.mkdir()
    (directory / "sitecustomize.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        f"marker = Path({str(marker)!r})\n"
        "class DenyChannel:\n"
        " def find_spec(self, name, *args):\n"
        f"  if name == {banned!r} or name.startswith({banned + '.'!r}):\n"
        "   marker.touch()\n"
        f"   raise RuntimeError({message!r})\n"
        "sys.meta_path.insert(0, DenyChannel())\n",
        encoding="utf-8")


def executable(name):
    path = os.environ.get(name)
    assert path and Path(path).is_file(), "请显式指定已安装的命令"
    return path


class Terminal:
    def __init__(self, master, slave, process):
        self.master, self.slave, self.process = master, slave, process
        self.captured = bytearray()
        self.screen = pyte.HistoryScreen(100, 30, history=10000)
        self.stream = pyte.Stream(self.screen)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.original = termios.tcgetattr(slave)
        self._cpr_pending = b""

    async def read(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return
        if not data:
            return
        self.captured.extend(data)
        parts = re.split(br"(\x1b\[6n)", self._cpr_pending + data)
        self._cpr_pending = b""
        for part in parts:
            if part == b"\x1b[6n":
                os.write(self.master, f"\x1b[{self.screen.cursor.y + 1};{self.screen.cursor.x + 1}R".encode())
            else:
                self.stream.feed(self.decoder.decode(part))

    async def until(self, predicate):
        try:
            async with asyncio.timeout(20):
                while not predicate():
                    await self.read()
                    await asyncio.sleep(.01)
        except TimeoutError:
            raise AssertionError("终端未达到预期\n可见：" + self.visible + "\n回滚：" + self.history) from None
        await self.read()

    def send(self, text):
        os.write(self.master, text.encode() if isinstance(text, str) else text)

    @property
    def history(self):
        lines = []
        for line in self.screen.history.top:
            lines.append("".join(cell.data for _, cell in sorted(line.items())))
        return "\n".join(lines)

    @property
    def visible(self):
        return "\n".join("".join(self.screen.buffer[row][column].data for column in range(self.screen.columns))
                         for row in range(self.screen.lines))

    async def quit(self):
        self.send("/quit\r")
        await self.until(lambda: "确认退出" in self.visible)
        self.send(b"\x1b[B\r")
        await self.until(lambda: self.process.returncode is not None)
        assert await self.process.wait() == 0


@asynccontextmanager
async def terminal(tmp_path, reply, extra=()):
    command = executable("DSH_LUA_TUI_EXECUTABLE")
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    home = tmp_path / "home"
    guard = tmp_path / "tui-guard"
    marker = tmp_path / "tui-imported-cli"
    deny_channel(guard, marker, "dsh_lua.channels.cli", "TUI不得导入CLI")
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    os.set_blocking(master, False)
    process = None
    async with helpers.endpoint(reply) as (url, requests):
        env = {key: value for key, value in os.environ.items() if key not in {
            "DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_LUA_HOME", "PYTHONPATH"}}
        env.update(DSH_BASE_URL=url.removesuffix("/v1/responses"), MODEL="规划验收模型",
                   DSH_LUA_HOME=str(home), PYTHONPATH=str(guard), TERM="xterm-256color")
        try:
            process = await asyncio.create_subprocess_exec(
                command, "--workspace", str(workspace), *extra,
                stdin=slave, stdout=slave, stderr=slave, env=env)
            view = Terminal(master, slave, process)
            await view.until(lambda: "选择模型" in view.visible)
            yield view, requests
            assert not marker.exists()
        finally:
            if process is not None and process.returncode is None:
                process.kill()
                await process.wait()
            os.close(master)
            os.close(slave)


async def enter_chat(view):
    view.send(b"\r")
    await view.until(lambda: "输入提示词" in view.visible or "Enter发送" in view.visible)


def idle(view):
    return "运行" not in view.visible.split("| ")[-1]


async def planning_reply(requests, writer):
    request = requests[-1]
    if "<goal_round>" in json.dumps(request, ensure_ascii=False):
        await send(writer, complete("目标轮结束"))
        return
    outputs = [item for item in request["input"] if item.get("type") == "function_call_output"]
    if not outputs:
        await send(writer, complete(output=[
            tool_call("todo_write", "todo-tui", {"todos": [{"content": "记下", "status": "pending"}]}),
            tool_call("create_goal", "goal-tui", {"objective": "把回执打上屏幕", "max_goal_rounds": 1}),
            tool_call("get_goal", "get-tui", {}),
        ]))
        return
    await send(writer, complete("三次工具已返回"))


def planning_ready(view):
    text = screen_text(view)
    return all(mark in text for mark in _PLANNING_MARKS) and "助手：目标轮结束" in text and idle(view)


async def team_reply(requests, writer):
    request = requests[-1]
    if "<goal_round>" in json.dumps(request, ensure_ascii=False):
        await send(writer, complete("目标轮结束"))
        return
    outputs = [item for item in request["input"] if item.get("type") == "function_call_output"]
    parsed = {item["call_id"]: json.loads(item["output"]) for item in outputs}
    if not outputs:
        await send(writer, complete(output=[
            tool_call("team_task_create", "team-create", {"subject": "上屏", "description": "确认回执"}),
        ]))
        return
    if "team-update" not in parsed:
        created = parsed["team-create"]["value"]
        await send(writer, complete(output=[
            tool_call("team_task_get", "team-get", {"task_id": created["id"]}),
            tool_call("team_task_list", "team-list", {}),
            tool_call("team_task_update", "team-update", {
                "task_id": created["id"], "expected_revision": created["revision"], "action": "claim",
            }),
        ]))
        return
    await send(writer, complete("四个任务工具已返回"))


def team_ready(view):
    text = screen_text(view)
    flat = text.replace("\n", "")
    return all(mark in text for mark in _TEAM_MARKS) and "task-" in flat and "助手：四个任务工具已返回" in text and idle(view)


def materialize(tmp_path, kind):
    path = tmp_path / "assembly.json"
    if kind == "missing":
        return path
    if kind == "special":
        path.mkdir()
        return path
    if kind == "oversize":
        path.write_bytes(b" " * (1024 * 1024 + 1))
        return path
    payload = {"broken": "{", "duplicate": '{"user_overlay":[],"user_overlay":[]}',
               "unknown": '{"profile":"history"}'}[kind]
    path.write_text(payload, encoding="utf-8")
    return path


async def forbid(writer):
    raise AssertionError("此时不得请求模型")


def closed_env(tmp_path, url, guard):
    env = {key: value for key, value in os.environ.items() if key not in {
        "DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_LUA_HOME", "PYTHONPATH"}}
    env.update(DSH_BASE_URL=url.removesuffix("/v1/responses"), MODEL="规划验收模型",
               DSH_LUA_HOME=str(tmp_path / "home"), PYTHONPATH=str(guard))
    return env


@pytest.mark.parametrize("kind", ["missing", "special", "oversize", "broken", "duplicate", "unknown"])
@bounded
async def test_ac_ui_136(tmp_path, kind):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    guard = tmp_path / "tui-guard"
    marker = tmp_path / "tui-imported-cli"
    deny_channel(guard, marker, "dsh_lua.channels.cli", "TUI不得导入CLI")
    path = materialize(tmp_path, kind)
    async with helpers.endpoint(forbid) as (url, requests):
        process = await asyncio.create_subprocess_exec(
            executable("DSH_LUA_TUI_EXECUTABLE"), "--workspace", str(workspace), "--config", str(path),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=closed_env(tmp_path, url, guard))
        stdout, stderr = await process.communicate()
    assert process.returncode == 2, (stdout, stderr)
    assert stderr.decode() == _INVALID + "\n"
    assert "选择模型" not in stdout.decode()
    assert "请在POSIX交互终端运行此命令" not in stderr.decode()
    assert not (tmp_path / "home" / "projects").exists()
    assert requests == [] and not marker.exists()


@bounded
async def test_ac_ui_137(tmp_path):
    outside = tmp_path / "outside.json"
    team_file(outside, is_enabled=False)
    decoy = tmp_path / "workspace"
    decoy.mkdir()
    team_file(decoy / "assembly.json")

    async def reply(writer):
        await send(writer, complete("常驻工具已看见"))

    async with terminal(tmp_path, reply, ("--config", str(outside))) as (view, requests):
        await enter_chat(view)
        view.send("看有哪些工具\r")
        await view.until(lambda: "助手：常驻工具已看见" in screen_text(view) and idle(view))
        names = tool_names(requests[0])
        assert {"todo_write", "create_goal", "get_goal"} <= names
        assert not names & _TEAM
        await view.quit()


@bounded
async def test_ac_ui_138(tmp_path):
    legal = tmp_path / "legal.json"
    plain_file(legal)
    guard = tmp_path / "tui-guard"
    marker = tmp_path / "tui-imported-cli"
    deny_channel(guard, marker, "dsh_lua.channels.cli", "TUI不得导入CLI")
    async with helpers.endpoint(forbid) as (url, requests):
        process = await asyncio.create_subprocess_exec(
            executable("DSH_LUA_TUI_EXECUTABLE"), "--project", "closed-history", "--config", str(legal),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=closed_env(tmp_path, url, guard))
        stdout, stderr = await process.communicate()
    assert process.returncode == 2, (stdout, stderr)
    assert stderr.decode() == _HISTORY + "\n"
    assert "invalid_cli_config" not in stderr.decode()
    text = stdout.decode()
    assert "选择模型" not in text and "项目历史" not in text and "只读历史" not in text
    assert not (tmp_path / "home" / "projects").exists()
    assert requests == [] and not marker.exists()


@bounded
async def test_ac_ui_139(tmp_path):
    async def reply(writer):
        await planning_reply(requests, writer)

    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send(_PLANNING + "\r")
        await view.until(lambda: planning_ready(view))
        text = screen_text(view)
        assert f"你：{_PLANNING}" in text
        assert all(mark in text for mark in _PLANNING_MARKS)
        await view.quit()


@bounded
async def test_ac_ui_140(tmp_path):
    async def reply(writer):
        await planning_reply(requests, writer)

    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send(_PLANNING + "\r")
        await view.until(lambda: planning_ready(view))
        await view.quit()
        text = screen_text(view)
        assert f"你：{_PLANNING}" in text
        assert all(mark in text for mark in _PLANNING_MARKS)


@bounded
async def test_ac_ui_141(tmp_path):
    configuration = tmp_path / "team.json"
    team_file(configuration)

    async def reply(writer):
        await team_reply(requests, writer)

    async with terminal(tmp_path, reply, ("--config", str(configuration))) as (view, requests):
        await enter_chat(view)
        view.send("请记下任务\r")
        await view.until(lambda: team_ready(view))
        text = screen_text(view).replace("\n", "")
        assert all(mark in text for mark in _TEAM_MARKS)
        assert "task-" in text
        await view.quit()


@bounded
async def test_ac_ui_142(tmp_path):
    configuration = tmp_path / "team.json"
    team_file(configuration)

    async def reply(writer):
        await team_reply(requests, writer)

    async with terminal(tmp_path, reply, ("--config", str(configuration))) as (view, requests):
        await enter_chat(view)
        view.send("请记下任务\r")
        await view.until(lambda: team_ready(view))
        assert "task-" in screen_text(view).replace("\n", "")
        view.send("/tasks\r")
        await view.until(lambda: _EMPTY_TASKS in view.visible)
        popup = popup_from(view, "后台任务")
        assert "task-" not in popup
        assert _EMPTY_TASKS in popup
        view.send(b"\x1b")
        await view.until(lambda: "后台任务" not in view.visible)
        await view.quit()


def directories(home):
    root = home / "projects"
    return sorted(path.relative_to(home).as_posix() for path in root.rglob("*") if path.is_dir())


def locate_root(home):
    projects = [path for path in (home / "projects").iterdir() if path.is_dir() and not path.name.startswith(".")]
    assert len(projects) == 1
    connection = sqlite3.connect(projects[0] / "state.sqlite3")
    try:
        rows = connection.execute("SELECT session_id FROM sessions WHERE depth=0").fetchall()
    finally:
        connection.close()
    assert len(rows) == 1
    return projects[0].name, rows[0][0]


@bounded
async def test_ac_ui_143(tmp_path):
    marker_text = "同一目录只读正文"

    async def reply(writer):
        await send(writer, complete("会话已写下"))

    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send(marker_text + "\r")
        await view.until(lambda: f"你：{marker_text}" in screen_text(view) and "助手：会话已写下" in screen_text(view) and idle(view))
        await view.quit()
    home = tmp_path / "home"
    project, session = locate_root(home)
    before = directories(home)
    guard = tmp_path / "cli-guard"
    marker = tmp_path / "cli-imported-tui"
    deny_channel(guard, marker, "dsh_lua.channels.tui", "CLI不得导入TUI")
    env = {key: value for key, value in os.environ.items() if key not in {
        "DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_LUA_HOME", "PYTHONPATH"}}
    env.update(DSH_LUA_HOME=str(home), PYTHONPATH=str(guard))
    process = await asyncio.create_subprocess_exec(
        executable("DSH_LUA_EXECUTABLE"), "history", "show", "--project", project, "--session", session,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
    stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode()
    assert marker_text in stdout.decode()
    assert directories(home) == before
    assert not marker.exists()


@bounded
async def test_ac_ui_144(tmp_path):
    async def reply(writer):
        await send(writer, complete("不会用到"))

    async with terminal(tmp_path, reply) as (view, requests):
        await enter_chat(view)
        view.send("/help\r")
        await view.until(lambda: "命令帮助" in view.visible)
        assert "/team" not in view.visible
        view.send(b"\x1b")
        await view.until(lambda: "命令帮助" not in view.visible)
        view.send("/")
        await view.until(lambda: "/help" in view.visible and "Tab补全" in view.visible)
        assert "/team" not in view.visible
        view.send("\x7f")
        await view.until(lambda: "Tab补全" not in view.visible)
        await view.quit()


@bounded
async def test_ac_ui_145(tmp_path):
    configuration = tmp_path / "team.json"
    team_file(configuration)

    async def reply(writer):
        await send(writer, complete("团队工具已露出"))

    async with terminal(tmp_path, reply, ("--config", str(configuration))) as (view, requests):
        await enter_chat(view)
        view.send("看更新参数\r")
        await view.until(lambda: "助手：团队工具已露出" in screen_text(view))
        tool = next(item for item in requests[0]["tools"] if item["name"] == "team_task_update")
        assert not schema_keys(tool["parameters"]) & _SCHEMA_BANNED
        await view.quit()
