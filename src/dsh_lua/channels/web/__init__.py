"""本机聊天网页：嵌入 Application，页面挂载侧栏。"""

import argparse
import asyncio
import base64
import json
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlparse, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from dsh_lua import ApplicationError, ApplicationSpec, ImageInput, RunInput, open_application
from dsh_lua.api import MAX_CONTEXT
from dsh_lua.channels.sidebar import project_event, project_session_events
from dsh_lua.host.configuration import disable_team_overlay
from dsh_lua.host.model_http import (
    EFFORTS, bind_tls_trust, make_transport, model_client_timeout, responses_endpoint, tls_context,
    tls_verify, validate_endpoint,
)

PAGE = Path(__file__).resolve().parent / "static"
SIDEBAR = Path(__file__).resolve().parents[1] / "sidebar" / "static"
HOST = "127.0.0.1"
PAGE_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
SIDEBAR_FILES = {
    "sidebar.js": "text/javascript; charset=utf-8",
    "sidebar.css": "text/css; charset=utf-8",
    "markdown.js": "text/javascript; charset=utf-8",
    "tools.js": "text/javascript; charset=utf-8",
    "contract.js": "text/javascript; charset=utf-8",
}


class RequestError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def parse_model(value):
    if not value or not (name := value.strip()):
        raise ApplicationError("invalid_model")
    if "[" not in name and "]" not in name:
        return name, None
    suffix = re.fullmatch(r"([^\[\]]+)\[([0-9]+)([kKmM]?)\]", name)
    if suffix is None or not (name := suffix[1].strip()):
        raise ApplicationError("invalid_max_context")
    digits = suffix[2].lstrip("0")
    if not digits or len(digits) > 19:
        raise ApplicationError("invalid_max_context")
    limit = int(digits) * {"": 1, "k": 1_000, "m": 1_000_000}[suffix[3].lower()]
    if limit > MAX_CONTEXT:
        raise ApplicationError("invalid_max_context")
    return name, limit


def chosen_effort(value):
    effort = value or "high"
    if effort not in EFFORTS:
        raise ApplicationError("invalid_effort")
    return effort


def _show_urls(base_url):
    validate_endpoint(base_url)
    url = urlsplit(base_url)
    path = url.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    show_path = f"{path}/api/show" if path else "/api/show"
    target = urlunsplit(url._replace(path=show_path, query="", fragment=""))
    if url.scheme == "http" and url.hostname == "localhost":
        port = f":{url.port}" if url.port is not None else ""
        return [urlunsplit(url._replace(netloc=host + port, path=show_path, query="", fragment=""))
                for host in ("[::1]", "127.0.0.1")]
    return [target]


def _context_length(payload, model):
    info = payload.get("model_info") if isinstance(payload, dict) else None
    if not isinstance(info, dict):
        return None
    value = info.get(f"{model}.context_length")
    if type(value) is int and 1 <= value <= MAX_CONTEXT:
        return value
    found = [item for key, item in info.items()
             if isinstance(key, str) and key.endswith(".context_length")
             and type(item) is int and 1 <= item <= MAX_CONTEXT]
    return found[0] if len(found) == 1 else None


def advertised_context(model, base_url):
    """读网关公布的窗口。读不到就空着，不补默认容量。"""
    if not model or not base_url:
        return None
    try:
        targets = _show_urls(base_url)
    except ApplicationError:
        return None
    body = json.dumps({"name": model}).encode()
    for target in targets:
        try:
            request = Request(target, data=body, headers={"Content-Type": "application/json"})
            context = tls_context()
            opened = urlopen(request, timeout=2) if context is None else urlopen(request, timeout=2, context=context)
            with opened as response:
                payload = json.loads(response.read().decode())
        except (ApplicationError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            continue
        length = _context_length(payload, model)
        if length is not None:
            return length
    return None


def fill_display_window(desk, base_url):
    if desk.max_context is None:
        desk.max_context = advertised_context(desk.model, base_url)


def public_usage(usage):
    if not isinstance(usage, dict) or usage.get("input_includes_cache") is not True:
        return None
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if any(type(usage.get(key)) is not int or not 0 <= usage[key] <= MAX_CONTEXT for key in fields):
        return None
    if usage["total_tokens"] < max(usage["input_tokens"], usage["output_tokens"]):
        return None
    cached = usage.get("cache_read_input_tokens", 0)
    if type(cached) is not int or not 0 <= cached <= usage["input_tokens"]:
        return None
    shown = {key: usage[key] for key in fields}
    shown["input_includes_cache"] = True
    if "cache_read_input_tokens" in usage:
        shown["cache_read_input_tokens"] = cached
    return shown


def project_home():
    value = os.environ.get("DSH_LUA_HOME", "~/.dsh-lua")
    if not value.strip() or "\x00" in value:
        raise ApplicationError("invalid_project_home")
    return Path(value).expanduser()


def local_ipv4():
    found = {"127.0.0.1"}
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("1.1.1.1", 80))
        found.add(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    return found


def allowed_hosts(listen, port):
    if listen in {"0.0.0.0", "::"}:
        names = local_ipv4() | {"localhost", socket.gethostname()}
    else:
        names = {listen}
    return {f"{name}:{port}" for name in names}


def listen_urls(listen, port):
    if listen in {"0.0.0.0", "::"}:
        hosts = ["127.0.0.1", *sorted(ip for ip in local_ipv4() if ip != "127.0.0.1")]
    else:
        hosts = [listen]
    return [f"http://{host}:{port}/" for host in hosts]


def workspace_branch(workspace):
    current = Path(workspace).resolve()
    for directory in (current, *current.parents):
        git = directory / ".git"
        if not git.exists():
            continue
        if git.is_file():
            line = git.read_text(encoding="utf-8", errors="replace").strip()
            if not line.startswith("gitdir:"):
                return ""
            target = Path(line.split(":", 1)[1].strip())
            git = target if target.is_absolute() else (directory / target).resolve()
        head = git / "HEAD"
        if not head.is_file():
            return ""
        text = head.read_text(encoding="utf-8", errors="replace").strip()
        marker = "ref: refs/heads/"
        return text.removeprefix(marker) if text.startswith(marker) else text[:7]
    return ""


def _git(workspace, *args):
    try:
        return subprocess.run(
            ["git", "-C", str(workspace), *args],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(args, 1, "", "")


def _count_numstat(text):
    added = deleted = 0
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        if parts[0].isdigit():
            added += int(parts[0])
        if parts[1].isdigit():
            deleted += int(parts[1])
    return added, deleted


def workspace_changes(workspace):
    if not workspace_branch(workspace):
        return None
    if _git(workspace, "rev-parse", "--verify", "HEAD").returncode == 0:
        diff = _git(workspace, "diff", "--numstat", "HEAD")
        if diff.returncode != 0:
            return None
        added, deleted = _count_numstat(diff.stdout)
    else:
        staged = _git(workspace, "diff", "--cached", "--numstat")
        unstaged = _git(workspace, "diff", "--numstat")
        if staged.returncode != 0 or unstaged.returncode != 0:
            return None
        added, deleted = _count_numstat(staged.stdout)
        more_added, more_deleted = _count_numstat(unstaged.stdout)
        added += more_added
        deleted += more_deleted
    others = _git(workspace, "ls-files", "--others", "--exclude-standard", "-z")
    if others.returncode == 0:
        root = Path(workspace).resolve()
        for name in others.stdout.split("\0"):
            if not name:
                continue
            path = (root / name).resolve()
            if root not in path.parents or not path.is_file() or path.stat().st_size > 1_000_000:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if b"\0" in data:
                continue
            added += data.count(b"\n") + (0 if not data or data.endswith(b"\n") else 1)
    return {"added": added, "deleted": deleted}


COMMIT_PROMPT = "用户点击了提交。请查看当前工作区改动，按提交规则写入当前分支。不要推送。"


def workspace_dirty(workspace):
    """有 Git 头且工作区有改动时，才允许把提交请求交给当前会话。"""
    if not workspace_branch(workspace):
        raise ApplicationError("commit_failed")
    status = _git(workspace, "status", "--porcelain")
    if status.returncode != 0:
        raise ApplicationError("commit_failed")
    if not status.stdout.strip():
        raise ApplicationError("nothing_to_commit")


def resolve_asset(url_path):
    page = PAGE_FILES.get(url_path)
    if page:
        name, kind = page
        target = PAGE / name
        return (target, kind) if target.is_file() else None
    if not url_path.startswith("/sidebar/"):
        return None
    name = url_path.removeprefix("/sidebar/")
    kind = SIDEBAR_FILES.get(name)
    if kind is None:
        return None
    target = (SIDEBAR / name).resolve()
    if SIDEBAR not in target.parents or not target.is_file():
        return None
    return target, kind


class Desk:
    """当前进程里的聊天状态。名单只含根会话。"""

    def __init__(self, app, workspace, permission, *, model, effort, max_context):
        self.app = app
        self.workspace = Path(workspace)
        self.permission = permission
        self.model = model
        self.effort = effort
        self.max_context = max_context
        self.usage = None
        self.session_id = None
        self.turn_id = None
        self.events = []
        self.running = False
        self.error = None
        self.project_id = None
        self._follow = None
        self._lock = asyncio.Lock()
        self._changes = None
        self._changes_at = 0.0

    async def prepare(self):
        info = await self.app.invoke("project_info", {})
        self.project_id = info["project_id"]

    def snapshot(self):
        return {
            "session_id": self.session_id,
            "running": self.running,
            "error": self.error,
            "workspace": str(self.workspace),
            "permission": self.permission,
            "branch": workspace_branch(self.workspace),
            "changes": self._workspace_changes(),
            "events": list(self.events),
            "model": self.model,
            "effort": self.effort,
            "max_context": self.max_context,
            "usage": self.usage,
        }

    def _workspace_changes(self):
        now = time.monotonic()
        if self._changes_at and now - self._changes_at < 1:
            return self._changes
        self._changes = workspace_changes(self.workspace)
        self._changes_at = now
        return self._changes

    def _push(self, item):
        index = next((i for i, previous in enumerate(self.events) if previous["id"] == item["id"]), None)
        if index is None:
            self.events.append(item)
        else:
            self.events[index] = item

    def _take_usage(self, frame):
        if frame.get("session_id") != self.session_id or frame.get("purpose") == "compaction":
            return
        kind = frame.get("kind")
        if kind == "model_input":
            self.usage = None
        elif kind == "model_output":
            self.usage = public_usage(frame.get("usage"))

    def _record(self, frame):
        if frame.get("session_id") != self.session_id:
            return
        self._take_usage(frame)
        item = project_event(frame)
        if not item:
            return
        # 观察从会话开头重放。旧提问和审批不能再进当前快照
        if item["kind"] in ("question", "approval") and item.get("turn_id") != self.turn_id:
            return
        self._push(item)

    async def sessions(self):
        try:
            listing = await self.app.invoke("list_sessions", {"project_id": self.project_id})
        except ApplicationError as error:
            if error.code == "project_not_found":
                return {"sessions": []}
            raise
        roots = []
        for item in listing.get("sessions") or []:
            if item.get("depth", 0) != 0:
                continue
            roots.append({
                "session_id": item["session_id"],
                "title": item.get("title") or "",
            })
        return {"sessions": roots}

    async def _root_ids(self):
        return {item["session_id"] for item in (await self.sessions())["sessions"]}

    async def _load_history(self, session_id):
        await self.app.invoke("resume_session", {"session_id": session_id})
        frames, cursor = [], 0
        while True:
            page = await self.app.invoke("read_events", {
                "project_id": self.project_id, "session_id": session_id,
                "after_seq": cursor, "limit": 100,
            })
            frames.extend(page["events"])
            nxt = page["next_after_seq"]
            if not page["events"] or nxt == cursor:
                break
            cursor = nxt
        self.session_id = session_id
        self.events = project_session_events(frames)
        self.usage = None
        for frame in frames:
            self._take_usage(frame)
        self.error = None

    async def select(self, session_id):
        async with self._lock:
            if self.running:
                raise ApplicationError("session_busy")
            if not isinstance(session_id, str) or session_id not in await self._root_ids():
                raise ApplicationError("session_not_found")
            await self._load_history(session_id)
            return {"session_id": self.session_id}

    async def new_session(self):
        async with self._lock:
            if self.running:
                raise ApplicationError("session_busy")
            self.session_id = None
            self.turn_id = None
            self.events = []
            self.usage = None
            self.error = None
            return {"cleared": True}

    async def say(self, text, session_id, images=()):
        async with self._lock:
            if self.running:
                raise ApplicationError("session_busy")
            if not isinstance(text, str) or not text.strip():
                raise ApplicationError("invalid_turn_input")
            target = session_id or self.session_id
            if target is not None and target not in await self._root_ids() and target != self.session_id:
                raise ApplicationError("session_not_found")
            handle = await self.app.start_turn(RunInput(
                prompt=text.strip(), session_id=target, images=images,
            ))
            self.session_id = handle.session_id
            self.turn_id = handle.turn_id
            self.running = True
            self.usage = None
            self.error = None
            self._follow = asyncio.create_task(self._watch(handle.session_id))
            return {"session_id": self.session_id, "turn_id": self.turn_id}

    async def commit(self):
        workspace_dirty(self.workspace)
        return await self.say(COMMIT_PROMPT, self.session_id)

    async def _watch(self, session_id):
        cursor = 0
        try:
            while True:
                page = await self.app.invoke("observe", {"session_id": session_id, "after_event_id": cursor})
                cursor = page["cursor"]
                for frame in page["events"]:
                    self._record(frame)
                if page["is_settled"]:
                    break
            result = await self.app.invoke("wait", {"session_id": session_id})
            self._push({
                "id": f"settled:{self.turn_id}", "turn_id": self.turn_id,
                "kind": "settled", "state": result.get("state"), "code": result.get("code"),
            })
        except ApplicationError as error:
            self.error = error.code
        finally:
            self.running = False
            self.turn_id = None
            if self.session_id:
                try:
                    await self._load_history(self.session_id)
                except ApplicationError:
                    pass

    async def stop(self):
        if not self.session_id or not self.turn_id:
            return {"stopped": False}
        stopped = await self.app.cancel_turn(self.session_id, self.turn_id)
        return {"stopped": stopped is True}

    async def decide(self, request_id, decision):
        if decision not in {"allow", "deny"}:
            raise ApplicationError("invalid_approval_decision")
        accepted = await self.app.respond_approval(request_id, decision)
        return {"accepted": accepted is True}

    async def answer(self, request_id, answers):
        if not isinstance(request_id, str) or not isinstance(answers, dict):
            raise ApplicationError("invalid_question_answers")
        accepted = await self.app.invoke("respond_question", {"request_id": request_id, "answers": answers})
        return {"accepted": accepted is True}


def images_from(raw):
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > 8:
        raise ApplicationError("invalid_image")
    images = []
    for item in raw:
        if not isinstance(item, str):
            raise ApplicationError("invalid_image")
        try:
            data = base64.b64decode(item, validate=True)
        except ValueError as error:
            raise ApplicationError("invalid_image") from error
        images.append(ImageInput(data))
    return tuple(images)


def _parser():
    parser = argparse.ArgumentParser(prog="dsh-lua-web", description="在浏览器与本地智能体对话")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="任务所在工作区")
    parser.add_argument("--port", type=int, default=0, help="本机监听端口，默认自动分配")
    parser.add_argument("--listen", default=HOST, help="监听地址，默认 127.0.0.1")
    parser.add_argument("--permission-mode", choices=("read-only", "workspace-write", "danger-full-access"),
                        default="read-only", help="文件权限，默认只读")
    parser.add_argument("--extra-writable-dir", type=Path, action="append", default=[],
                        help="可写档额外允许写入的目录，可重复指定")
    parser.add_argument("--disable-team-mode", action="store_true", help="关闭团队模式，已存开启的会话也关掉")
    parser.add_argument("--tls-trust", type=Path, default=None, help="额外 TLS CA 文件，覆盖 DSH_TLS_TRUST")
    parser.add_argument("--approval-policy", choices=("ask", "never"), default="ask", help="待审操作，默认询问")
    parser.add_argument("--model", default=os.environ.get("MODEL"), help="模型名称，默认读取 MODEL")
    parser.add_argument("--effort", default=os.environ.get("EFFORT") or "high", help="推理档位，默认 high")
    return parser


async def open_desk(args, *, model_transport=None, project_home_path=None, caller_overlay=None):
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        raise ApplicationError("invalid_workspace")
    model, maximum = parse_model(getattr(args, "model", None))
    effort = chosen_effort(getattr(args, "effort", None))
    overlay = caller_overlay
    if getattr(args, "disable_team_mode", False):
        overlay = disable_team_overlay({"caller_overlay": list(overlay or ())})["caller_overlay"]
    spec = ApplicationSpec(
        workspace=workspace,
        project_home=project_home_path or project_home(),
        model_transport=model_transport,
        permission_mode=args.permission_mode,
        approval_policy=args.approval_policy,
        extra_writable_dirs=tuple(args.extra_writable_dir),
        caller_overlay=overlay,
        max_context=maximum,
    )
    stack = open_application(spec)
    app = await stack.__aenter__()
    desk = Desk(app, workspace, args.permission_mode, model=model, effort=effort, max_context=maximum)
    desk._stack = stack
    await desk.prepare()
    return desk


class ChatServer(ThreadingHTTPServer):
    def __init__(self, desk, loop, port=0, listen=HOST):
        super().__init__((listen, port), Handler)
        self.desk = desk
        self.loop = loop
        self.listen = listen


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.server.loop).result(timeout=120)

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _guard(self, mutation=False):
        host = self.headers.get("Host")
        if host not in allowed_hosts(self.server.listen, self.server.server_port):
            raise RequestError("forbidden_host", 403)
        origin = self.headers.get("Origin")
        if origin is not None and origin != "http://" + host:
            raise RequestError("forbidden_origin", 403)
        if mutation and self.headers.get("X-Dsh-Lua-Web") != "1":
            raise RequestError("missing_web_header", 403)

    def do_GET(self):
        try:
            self._guard()
            path = urlparse(self.path).path
            if path == "/api/sessions":
                self._json(200, self._call(self.server.desk.sessions()))
                return
            if path == "/api/feed":
                self._json(200, self.server.desk.snapshot())
                return
            asset = resolve_asset(path)
            if asset is None:
                self.send_error(404)
                return
            file, content_type = asset
            body = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except RequestError as error:
            self._json(error.status, {"code": error.code})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        path = urlparse(self.path).path
        if length > (12_000_000 if path == "/api/say" else 32_000):
            self._json(413, {"code": "payload_too_large"})
            return
        try:
            self._guard(mutation=True)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except RequestError as error:
            self._json(error.status, {"code": error.code})
            return
        except json.JSONDecodeError:
            self._json(400, {"code": "invalid_json"})
            return
        desk = self.server.desk
        try:
            if path == "/api/say":
                self._json(200, self._call(desk.say(
                    payload.get("text"), payload.get("session_id"), images_from(payload.get("images")),
                )))
                return
            if path == "/api/select":
                self._json(200, self._call(desk.select(payload.get("session_id"))))
                return
            if path == "/api/new":
                self._json(200, self._call(desk.new_session()))
                return
            if path == "/api/decide":
                self._json(200, self._call(desk.decide(payload.get("request_id"), payload.get("decision"))))
                return
            if path == "/api/answer":
                self._json(200, self._call(desk.answer(payload.get("request_id"), payload.get("answers"))))
                return
            if path == "/api/stop":
                self._json(200, self._call(desk.stop()))
                return
            if path == "/api/commit":
                self._json(200, self._call(desk.commit()))
                return
        except ApplicationError as error:
            self._json(409, {"code": error.code})
            return
        except Exception:
            self._json(500, {"code": "bridge_failed"})
            return
        self.send_error(404)


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        import httpx
        model, _maximum = parse_model(args.model)
        effort = chosen_effort(args.effort)
        bind_tls_trust(args.tls_trust)
        endpoint = responses_endpoint(os.environ.get("DSH_BASE_URL"))
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, name="dsh-lua-web", daemon=True).start()

        async def boot():
            client = httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=model_client_timeout(), verify=tls_verify(),
            )
            transport = make_transport(
                client, endpoint, model, os.environ.get("DSH_API_KEY"), effort=effort,
            )
            desk = await open_desk(args, model_transport=transport)
            fill_display_window(desk, os.environ.get("DSH_BASE_URL"))
            desk._client = client
            return desk

        desk = asyncio.run_coroutine_threadsafe(boot(), loop).result(timeout=30)
        with ChatServer(desk, loop, args.port, args.listen) as server:
            for url in listen_urls(args.listen, server.server_port):
                print(f"打开 {url}", flush=True)
            print(f"权限 {args.permission_mode}；模型及凭据继承启动环境，Ctrl+C停止", flush=True)
            try:
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                return 0
            finally:
                async def shutdown():
                    await desk._stack.__aexit__(None, None, None)
                    await desk._client.aclose()
                asyncio.run_coroutine_threadsafe(shutdown(), loop).result(timeout=30)
                loop.call_soon_threadsafe(loop.stop)
        return 0
    except (ApplicationError, ValueError, OSError) as error:
        parser.error(str(error) if not isinstance(error, ApplicationError) else error.code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
