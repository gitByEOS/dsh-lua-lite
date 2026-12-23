"""本机聊天网页：名单、续聊、停止、审批和同源边界。"""

import asyncio
from http.client import HTTPConnection
import json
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


async def _open(tmp_path, model, overlay=None, **fields):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    args, home = _args(workspace, tmp_path / "home")
    for key, value in fields.items():
        setattr(args, key, value)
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


def test_ac_cw_015(tmp_path):
    async def model(request):
        tools = [item for item in request.get("messages") or [] if item.get("role") == "tool"]
        users = [item for item in request.get("messages") or [] if item.get("role") == "user"]
        if len(users) > 1:
            yield "续上了"
            return
        if tools:
            yield "收到回答"
            return
        yield {"kind": "tool_calls", "calls": [{
            "id": "ask-1", "name": "ask_user",
            "arguments": {"questions": [{"id": "pick", "prompt": "选哪个", "options": [
                {"id": "a", "label": "甲"}, {"id": "b", "label": "乙"},
            ]}]},
        }]}

    async def run():
        desk = await _open(tmp_path, model)
        try:
            first = await desk.say("先问", None)
            request_id = None
            for _ in range(200):
                pending = [item for item in desk.events if item["kind"] == "question"]
                if pending:
                    request_id = pending[0]["request_id"]
                    break
                await asyncio.sleep(0.02)
            assert request_id
            assert (await desk.answer(request_id, {"pick": "a"}))["accepted"] is True
            await _idle(desk)
            settled = []
            for _ in range(200):
                settled = [item for item in desk.snapshot()["events"] if item["kind"] == "question"]
                if settled and settled[0].get("answers") == {"pick": "a"}:
                    break
                await asyncio.sleep(0.02)
            assert len(settled) == 1 and settled[0]["answers"] == {"pick": "a"}
            await desk.say("继续", first["session_id"])
            for _ in range(200):
                live = [item for item in desk.events if item["kind"] == "question" and item.get("state") != "answered"]
                if live:
                    raise AssertionError("续聊又带回了未结算提问")
                if not desk.running:
                    break
                await asyncio.sleep(0.02)
            await _idle(desk)
            history = [item for item in desk.snapshot()["events"] if item["kind"] == "question"]
            assert len(history) == 1 and history[0]["answers"] == {"pick": "a"}
            assert any(item["kind"] == "draft" and "续上了" in item["text"] for item in desk.snapshot()["events"])
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_016(tmp_path):
    args = web._parser().parse_args(["--workspace", "/tmp"])
    assert args.effort == "high"
    assert web.parse_model("fake[128k]") == ("fake", 128000)
    script = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
    assert 'text === "extra high" || text === "xhigh" ? "xhigh"' in script
    assert "Extra High" not in script
    assert "changesLabel.textContent = \"更改\"" in script
    assert 'commitText.textContent = "提交"' in script
    assert "permissionLabel" in script and "branchText" in script

    async def model(_request):
        yield "好"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            snap = desk.snapshot()
            assert snap["model"] == "fake" and snap["effort"] == "high"
        finally:
            await desk._stack.__aexit__(None, None, None)
        other = tmp_path / "xhigh"
        other.mkdir()
        desk = await _open(other, model, effort="xhigh")
        try:
            assert desk.snapshot()["effort"] == "xhigh"
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_017(tmp_path):
    script = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
    css = (web.SIDEBAR / "sidebar.css").read_text(encoding="utf-8")
    assert "input_tokens / max_context" in script or "used * 100 / maximum" in script
    assert "已使用 ${fill.percent}% 上下文" in script
    assert "${formatTokens(fill.used)} / ${formatTokens(fill.maximum)} token" in script
    assert "缓存命中 ${hit}%" in script
    assert "formatCacheHitPercent(usage.cache_read_input_tokens, usage.input_tokens, 1)" in script
    assert "超限" in script
    assert "Math.min(Math.round(used * 100 / maximum), 100)" in script
    assert "model-percent" not in script
    assert "context-tip" in script
    assert ".context-tip" in css
    assert "border-radius: 8px" in css

    async def model(_request):
        yield {"kind": "model_usage", "usage": {
            "input_tokens": 25600, "output_tokens": 10, "total_tokens": 25610,
            "input_includes_cache": True, "cache_read_input_tokens": 12800,
        }}
        yield "好"

    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        args, home = _args(workspace, tmp_path / "home")
        args.model = "fake[128k]"
        desk = await web.open_desk(args, model_transport=model, project_home_path=home)
        try:
            await desk.say("计量", None)
            await _idle(desk)
            snap = desk.snapshot()
            assert snap["max_context"] == 128000
            assert snap["usage"]["input_tokens"] == 25600
            assert snap["usage"]["input_includes_cache"] is True
            assert snap["usage"]["cache_read_input_tokens"] == 12800
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_018(tmp_path):
    script = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
    css = (web.SIDEBAR / "sidebar.css").read_text(encoding="utf-8")
    assert "未声明窗口" in script
    assert "窗口 ${formatTokens(snapshot.max_context)}" in script
    assert "0%" not in script
    assert "context-tip" in script
    assert ".model.empty .ring-fill" in css
    assert "stroke: #6b6f76" in css
    assert ".context-tip" in css

    async def model(_request):
        yield "好"

    async def run():
        desk = await _open(tmp_path, model)
        try:
            snap = desk.snapshot()
            assert snap["max_context"] is None
            assert snap["usage"] is None
            await desk.say("无计量", None)
            await _idle(desk)
            snap = desk.snapshot()
            assert snap["max_context"] is None
            assert snap["usage"] is None
        finally:
            await desk._stack.__aexit__(None, None, None)

    asyncio.run(run())


def test_ac_cw_019(tmp_path):
    seen = []

    class Show(web.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            seen.append(payload.get("name"))
            body = json.dumps({"model_info": {"fake.context_length": 353000}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = web.ThreadingHTTPServer(("127.0.0.1", 0), Show)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert web.advertised_context("fake", base) == 353000
        assert seen == ["fake"]

        async def model(_request):
            yield "好"

        async def run():
            desk = await _open(tmp_path, model)
            try:
                web.fill_display_window(desk, base)
                snap = desk.snapshot()
                assert snap["max_context"] == 353000
                assert desk.app._max_context is None
            finally:
                await desk._stack.__aexit__(None, None, None)
            other = tmp_path / "declared"
            other.mkdir()
            workspace = other / "workspace"
            workspace.mkdir()
            args, home = _args(workspace, other / "home")
            args.model = "fake[128k]"
            desk = await web.open_desk(args, model_transport=model, project_home_path=home)
            try:
                web.fill_display_window(desk, base)
                assert desk.snapshot()["max_context"] == 128000
                assert desk.app._max_context == 128000
            finally:
                await desk._stack.__aexit__(None, None, None)

        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ac_cw_020():
    script = (web.SIDEBAR / "sidebar.js").read_text(encoding="utf-8")
    assert 'listen(input, "paste", pasteImages)' in script
    assert '["image/png", "image/jpeg"]' in script
    assert "5 * 1024 * 1024" in script
    assert "if (!files.length) return" in script


def test_ac_cw_021(tmp_path):
    args = web._parser().parse_args(["--disable-team-mode"])
    assert args.disable_team_mode is True
    team = {"team_task_create", "team_task_get", "team_task_list", "team_task_update"}
    seen = []

    async def model(request):
        seen.append({item["name"] for item in request.get("tools") or []})
        yield "看到工具"

    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        home = tmp_path / "home"
        opened, _ = _args(workspace, home)
        desk = await web.open_desk(opened, model_transport=model, project_home_path=home)
        try:
            first = await desk.say("先开启", None)
            await _idle(desk)
            session = first["session_id"]
        finally:
            await desk._stack.__aexit__(None, None, None)
        assert seen[-1] >= team
        closed, _ = _args(workspace, home)
        closed.disable_team_mode = True
        desk = await web.open_desk(closed, model_transport=model, project_home_path=home)
        try:
            await desk.say("再关掉", session)
            await _idle(desk)
        finally:
            await desk._stack.__aexit__(None, None, None)
        assert not seen[-1] & team
        fresh_dir = tmp_path / "fresh"
        fresh_dir.mkdir()
        fresh, _ = _args(fresh_dir, tmp_path / "fresh-home")
        fresh.disable_team_mode = True
        desk = await web.open_desk(fresh, model_transport=model, project_home_path=tmp_path / "fresh-home")
        try:
            await desk.say("新会话关闭", None)
            await _idle(desk)
        finally:
            await desk._stack.__aexit__(None, None, None)
        assert not seen[-1] & team

    asyncio.run(run())


def test_ac_cw_022(tmp_path, monkeypatch):
    import ssl
    from http.server import ThreadingHTTPServer

    args = web._parser().parse_args(["--tls-trust", str(tmp_path / "ca.pem")])
    assert args.tls_trust == tmp_path / "ca.pem"
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", str(key),
        "-out", str(cert), "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1",
        "-addext", "subjectAltName=IP:127.0.0.1",
    ], check=True, capture_output=True)

    class Show(web.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            body = json.dumps({"model_info": {"fake.context_length": 353000}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Show)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"https://127.0.0.1:{server.server_port}"
    try:
        monkeypatch.delenv("DSH_TLS_TRUST", raising=False)
        assert web.advertised_context("fake", base) is None
        monkeypatch.setenv("DSH_TLS_TRUST", str(cert))
        assert web.advertised_context("fake", base) == 353000
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
