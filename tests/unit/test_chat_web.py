"""本机聊天网页：名单、续聊、停止、审批和同源边界。"""

import asyncio
from http.client import HTTPConnection
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import threading

from dsh_lua import ApplicationError
from dsh_lua.channels import web


def _args(workspace, home):
    return SimpleNamespace(
        workspace=workspace, permission_mode="workspace-write",
        approval_policy="ask", model="fake", effort=None,
        extra_writable_dir=[],
    ), home


async def _open(tmp_path, model, overlay=None):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    args, home = _args(workspace, tmp_path / "home")
    desk = await web.open_desk(args, model_transport=model, project_home_path=home, caller_overlay=overlay)
    return desk


async def _idle(desk):
    for _ in range(200):
        if not desk.running:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("轮次没有结束")


def test_ac_cw_001():
    args = web._parser().parse_args(["--workspace", "/tmp", "--port", "4190"])
    assert args.workspace == Path("/tmp") and args.port == 4190
    assert args.permission_mode == "read-only"
    assert args.listen == "127.0.0.1"
    page = (web.PAGE / "index.html").read_text(encoding="utf-8")
    script = (web.PAGE / "app.js").read_text(encoding="utf-8")
    assert 'id="sessions"' in page and 'id="chat"' in page
    assert "Sidebar.mount" in script and "X-Dsh-Lua-Web" in script
    css = (web.PAGE / "app.css").read_text(encoding="utf-8")
    sidebar_css = (web.PAGE.parent.parent / "sidebar" / "static" / "sidebar.css").read_text(encoding="utf-8")
    assert "--bg: #151517" in css
    assert "var(--sidebar-background, #151517)" in sidebar_css
    assert "var(--sidebar-accent, #7aaaff)" in sidebar_css
    assert web.resolve_asset("/")[0].name == "index.html"
    assert web.resolve_asset("/sidebar/sidebar.js")[0].name == "sidebar.js"
    assert web.resolve_asset("/sidebar/../../pyproject.toml") is None


def test_ac_cw_002(tmp_path):
    async def model(_request):
        yield "你好，我在"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            first = await desk.say("第一句", None)
            await _idle(desk)
            snap = desk.snapshot()
            assert snap["session_id"] == first["session_id"]
            assert any(item["kind"] == "user" and item["text"] == "第一句" for item in snap["events"])
            assert any(item["kind"] == "draft" and "你好" in item["text"] for item in snap["events"])
            await desk.say("第二句", first["session_id"])
            await _idle(desk)
            texts = [item.get("text") for item in desk.snapshot()["events"] if item["kind"] == "user"]
            assert texts == ["第一句", "第二句"]
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_003(tmp_path):
    started = asyncio.Event()

    async def model(_request):
        started.set()
        await asyncio.Event().wait()
        yield "不应出现"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            await desk.say("停下", None)
            await started.wait()
            assert desk.running
            assert (await desk.stop())["stopped"] is True
            await _idle(desk)
            assert desk.running is False

            async def reply(_request):
                yield "继续"

            desk.app  # 保持同一应用，换不了模型；再发应能接纳
            # 取消后同一 Desk 再发。假模型仍阻塞，只验证能再次进入 running 后立刻停。
            started.clear()
            await desk.say("再来", desk.session_id)
            await started.wait()
            await desk.stop()
            await _idle(desk)
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_004(tmp_path):
    async def model(request):
        if any(item.get("role") == "tool" for item in request.get("messages") or []):
            yield "已处理"
            return
        yield {"kind": "tool_calls", "calls": [
            {"id": "read-1", "name": "read_file", "arguments": {"name": "missing.txt"}},
        ]}

    overlay = [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                "config": {"tools": {"read_file": "requires_approval"}}}]

    async def run():
        desk = await _open(tmp_path, model, overlay)
        try:
            await desk.say("读文件", None)
            request_id = None
            for _ in range(200):
                pending = [item for item in desk.events if item["kind"] == "approval"]
                if pending:
                    request_id = pending[0]["request_id"]
                    break
                await asyncio.sleep(0.02)
            assert request_id
            assert (await desk.decide(request_id, "deny"))["accepted"] is True
            assert (await desk.decide("missing", "allow"))["accepted"] is False
            await _idle(desk)
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_005(tmp_path):
    async def model(_request):
        yield "原回答"

    async def run():
        desk = await _open(tmp_path, model)
        first = await desk.say("原问题", None)
        await _idle(desk)
        session_id = first["session_id"]
        home = tmp_path / "home"
        workspace = tmp_path / "workspace"
        await desk._stack.__aexit__(None, None, None)

        args, _ = _args(workspace, home)
        again = await web.open_desk(args, model_transport=model, project_home_path=home)
        try:
            await again.select(session_id)
            snap = again.snapshot()
            assert snap["session_id"] == session_id
            assert any(item["kind"] == "user" and item["text"] == "原问题" for item in snap["events"])
            await again.say("续一句", session_id)
            await _idle(again)
            assert again.session_id == session_id
            texts = [item.get("text") for item in again.snapshot()["events"] if item["kind"] == "user"]
            assert "续一句" in texts
        finally:
            await again._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_006(tmp_path):
    async def model(_request):
        yield "答"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            first = await desk.say("一", None)
            await _idle(desk)
            await desk.new_session()
            assert desk.snapshot()["session_id"] is None
            assert desk.snapshot()["events"] == []
            second = await desk.say("二", None)
            await _idle(desk)
            assert second["session_id"] != first["session_id"]
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_007(tmp_path):
    async def model(_request):
        yield "答"

    async def run():
        desk = await _open(tmp_path, model)
        loop = asyncio.get_running_loop()
        server = web.ChatServer(desk, loop, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        try:
            def request(method, path, headers, body=None):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(method, path, body=body, headers=headers)
                response = conn.getresponse()
                payload = response.read()
                conn.close()
                return response.status, payload

            host = f"127.0.0.1:{port}"
            status, _ = request("GET", "/api/sessions", {"Host": "evil.example"})
            assert status == 403
            status, _ = request("POST", "/api/new", {
                "Host": host, "Origin": "http://evil.example",
                "X-Dsh-Lua-Web": "1", "Content-Type": "application/json",
            }, b"{}")
            assert status == 403
            status, _ = request("POST", "/api/new", {
                "Host": host, "Content-Type": "application/json",
            }, b"{}")
            assert status == 403
            status, body = request("GET", "/", {"Host": host})
            assert status == 200 and b"dsh-lua" in body
        finally:
            server.shutdown()
            server.server_close()
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_008(tmp_path):
    async def model(request):
        first = (request.get("messages") or [{}])[0]
        if first.get("source", {}).get("kind") == "agent-message":
            yield "子答"
            return
        users = [item for item in request.get("messages") or [] if item.get("role") == "user"]
        if len(users) == 1:
            yield {"kind": "tool_calls", "calls": [{
                "id": "child-1", "name": "subagent",
                "arguments": {"description": "子", "prompt": "子任务", "name": "child"},
            }]}
            return
        yield "根答"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            await desk.say("派生子", None)
            await _idle(desk)
            listing = await desk.app.invoke("list_sessions", {"project_id": desk.project_id})
            children = [item["session_id"] for item in listing["sessions"] if item.get("depth", 0) > 0]
            roots = (await desk.sessions())["sessions"]
            assert children
            assert all(item["session_id"] not in children for item in roots)
            try:
                await desk.select(children[0])
            except Exception as error:
                assert getattr(error, "code", "") == "session_not_found"
            else:
                raise AssertionError("子会话不能选定")
            assert desk.running is False
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_009(tmp_path):
    async def model(_request):
        yield "答"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            assert desk.snapshot()["branch"] == ""
        finally:
            await desk._stack.__aexit__(None, None, None)

        git = tmp_path / "workspace" / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/topic\n", encoding="utf-8")
        args, home = _args(tmp_path / "workspace", tmp_path / "home")
        again = await web.open_desk(args, model_transport=model, project_home_path=home)
        try:
            assert again.snapshot()["branch"] == "topic"
        finally:
            await again._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_010():
    page = (web.PAGE / "index.html").read_text(encoding="utf-8")
    script = (web.PAGE / "app.js").read_text(encoding="utf-8")
    assert 'id="new-session"' in page and page.count("新会话") == 1
    assert "onNewSession" not in script


def test_ac_cw_011(tmp_path):
    args = web._parser().parse_args(["--workspace", "/tmp", "--listen", "0.0.0.0"])
    assert args.listen == "0.0.0.0"
    sidebar = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
    assert "randomUUID" not in sidebar and "getRandomValues" in sidebar

    async def model(_request):
        yield "答"

    async def run():
        desk = await _open(tmp_path, model)
        loop = asyncio.get_running_loop()
        server = web.ChatServer(desk, loop, 0, "0.0.0.0")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        lan = next(ip for ip in sorted(web.local_ipv4()) if ip != "127.0.0.1")
        try:
            def request(host):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/", headers={"Host": host})
                response = conn.getresponse()
                payload = response.read()
                conn.close()
                return response.status, payload

            status, body = request(f"{lan}:{port}")
            assert status == 200 and b"dsh-lua" in body
            status, _ = request("evil.example")
            assert status == 403
        finally:
            server.shutdown()
            server.server_close()
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


def test_ac_cw_012(tmp_path):
    async def model(_request):
        yield "答"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            assert desk.snapshot()["changes"] is None
        finally:
            await desk._stack.__aexit__(None, None, None)

        workspace = tmp_path / "workspace"
        _git(workspace, "init")
        _git(workspace, "config", "user.name", "tester")
        _git(workspace, "config", "user.email", "tester@example.com")
        (workspace / "note.txt").write_text("one\ntwo\n", encoding="utf-8")
        _git(workspace, "add", "note.txt")
        _git(workspace, "commit", "-m", "seed")
        (workspace / "note.txt").write_text("one\nthree\n", encoding="utf-8")
        (workspace / "extra.txt").write_text("fresh\n", encoding="utf-8")

        args, home = _args(workspace, tmp_path / "home")
        again = await web.open_desk(args, model_transport=model, project_home_path=home)
        try:
            changes = again.snapshot()["changes"]
            assert changes == {"added": 2, "deleted": 1}
            started = await again.commit()
            await _idle(again)
            snap = again.snapshot()
            assert snap["session_id"] == started["session_id"]
            assert any(item["kind"] == "user" and item["text"] == web.COMMIT_PROMPT for item in snap["events"])
            log = subprocess.run(
                ["git", "-C", str(workspace), "log", "-1", "--pretty=%s"],
                check=True, capture_output=True, text=True,
            )
            assert log.stdout.strip() == "seed"
            status = subprocess.run(
                ["git", "-C", str(workspace), "status", "--porcelain"],
                check=True, capture_output=True, text=True,
            )
            assert status.stdout.strip()
            _git(workspace, "add", "-A")
            _git(workspace, "commit", "-m", "clean")
            again._changes_at = 0.0
            try:
                await again.commit()
            except ApplicationError as error:
                assert error.code == "nothing_to_commit"
            else:
                raise AssertionError("没有改动不能启动提交")
            assert again.running is False
        finally:
            await again._stack.__aexit__(None, None, None)

        sidebar = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
        script = (web.PAGE / "app.js").read_text(encoding="utf-8")
        assert "更改" in sidebar and "提交" in sidebar and "onCommit" in sidebar
        assert "commitMark.innerHTML = BRANCH_ICON" in sidebar
        assert sidebar.index("commitMark.innerHTML = BRANCH_ICON") < sidebar.index('commitText.textContent = "提交"')
        assert "branchMark.innerHTML = BRANCH_ICON" in sidebar
        assert "window.prompt" not in sidebar
        assert "无任何修改可提交" in sidebar and "nothing_to_commit" in sidebar
        assert "onCommit" in script and "/api/commit" in script
        assert "message" not in script.split("onCommit", 1)[1][:80]

    asyncio.run(run())


def test_ac_cw_013(tmp_path):
    args = web._parser().parse_args(["--permission-mode", "danger-full-access"])
    assert args.permission_mode == "danger-full-access"
    assert web._parser().parse_args([]).permission_mode == "read-only"
    try:
        web._parser().parse_args(["--permission-mode", "full"])
    except SystemExit:
        pass
    else:
        raise AssertionError("非法权限名应被拒绝")

    outside = tmp_path / "outside.txt"
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def model(request):
        if any(item.get("role") == "tool" for item in request.get("messages") or []):
            yield "已写出"
            return
        yield {"kind": "tool_calls", "calls": [{
            "id": "bash-1", "name": "bash",
            "arguments": {"command": f"printf 'outside\\n' > '{outside}'"},
        }]}

    async def run():
        desk_args = SimpleNamespace(
            workspace=workspace, permission_mode="danger-full-access",
            approval_policy="ask", model="fake", effort=None,
            extra_writable_dir=[],
        )
        desk = await web.open_desk(
            desk_args, model_transport=model, project_home_path=tmp_path / "home",
        )
        try:
            assert desk.snapshot()["permission"] == "danger-full-access"
            await desk.say("写到外面", None)
            await _idle(desk)
            assert outside.read_text(encoding="utf-8") == "outside\n"
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_014(tmp_path):
    extra = Path.home() / f".dsh-lua-cw-014-{os.getpid()}"
    extra.mkdir()
    target = extra / "pushed.txt"
    args = web._parser().parse_args([
        "--permission-mode", "workspace-write",
        "--extra-writable-dir", str(extra),
        "--extra-writable-dir", str(extra),
    ])
    assert args.extra_writable_dir == [extra, extra]
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def model(request):
        if any(item.get("role") == "tool" for item in request.get("messages") or []):
            yield "已写出"
            return
        yield {"kind": "tool_calls", "calls": [{
            "id": "bash-1", "name": "bash",
            "arguments": {"command": f"printf 'pushed\\n' > '{target}'"},
        }]}

    async def run():
        desk_args = SimpleNamespace(
            workspace=workspace, permission_mode="workspace-write",
            approval_policy="ask", model="fake", effort=None,
            extra_writable_dir=[extra],
        )
        desk = await web.open_desk(
            desk_args, model_transport=model, project_home_path=tmp_path / "home",
        )
        try:
            assert desk.snapshot()["permission"] == "workspace-write"
            await desk.say("写到额外目录", None)
            await _idle(desk)
            assert target.read_text(encoding="utf-8") == "pushed\n"
        finally:
            await desk._stack.__aexit__(None, None, None)
            target.unlink(missing_ok=True)
            extra.rmdir()

    asyncio.run(run())
