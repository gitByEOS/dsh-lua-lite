"""侧栏接入的最小宿主。

自己听端口并打开 Application。侧栏渠道只提供投影和静态文件。
在仓库根运行：

    python examples/sidebar/host.py --workspace /绝对路径

默认连本机 http://localhost:11434，模型 qwen3.8-flash，工作区可写。
环境变量 DSH_BASE_URL、MODEL 可以覆盖。网关要认证时再加 DSH_API_KEY。
"""

import argparse
import asyncio
import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx

import dsh_lua.channels.sidebar as sidebar_channel
from dsh_lua import ApplicationError, ApplicationSpec, ImageInput, RunInput, open_application
from dsh_lua.host.model_http import make_transport, model_client_timeout, responses_endpoint, tls_verify

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "static"
CHANNEL = Path(sidebar_channel.__file__).resolve().parent / "static"
HOST = "127.0.0.1"
_PAGE_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/host.js": ("host.js", "text/javascript; charset=utf-8"),
    "/drill.js": ("drill.js", "text/javascript; charset=utf-8"),
    "/drill.css": ("drill.css", "text/css; charset=utf-8"),
    "/round.js": ("round.js", "text/javascript; charset=utf-8"),
    "/capture.js": ("capture.js", "text/javascript; charset=utf-8"),
    "/capture.css": ("capture.css", "text/css; charset=utf-8"),
}

_loop = None
_desk = None
_workspace = None


class Desk:
    """当前进程里的一条会话，相同事件身份只保留最新投影。"""

    def __init__(self):
        self.app = None
        self.client = None
        self.stack = None
        self.session_id = None
        self.turn_id = None
        self.events = []
        self.running = False
        self.error = None
        self.permission = "workspace-write"

    def push(self, item):
        index = next((index for index, previous in enumerate(self.events) if previous["id"] == item["id"]), None)
        if index is None:
            self.events.append(item)
        else:
            self.events[index] = item


def record(desk, frame):
    item = sidebar_channel.project_event(frame)
    if item:
        desk.push(item)
    return item


def resolve_asset(url_path):
    """页面、打字脚本和渠道静态文件。越出目录返回 None。"""
    page = _PAGE_FILES.get(url_path)
    if page:
        name, kind = page
        return PAGE / name, kind
    if not url_path.startswith("/sidebar/"):
        return None
    target = (CHANNEL / url_path.removeprefix("/sidebar/")).resolve()
    if CHANNEL not in target.parents or not target.is_file():
        return None
    kind = "text/css; charset=utf-8" if target.suffix == ".css" else "text/javascript; charset=utf-8"
    return target, kind


def resolve_drill(workspace, url_path):
    """词库只读工作区根上的 drills.json。"""
    if url_path != "/drills.json" or workspace is None:
        return None
    root = workspace.resolve()
    target = (root / "drills.json").resolve()
    if target.parent != root or not target.is_file():
        return None
    return target


def _branch(workspace):
    """从工作区向上找到 Git 头，返回分支名。"""
    if workspace is None:
        return ""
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


def _model_name(value):
    name = value.strip()
    bracket = name.find("[")
    return name[:bracket].strip() if bracket >= 0 else name


async def open_desk(workspace):
    desk = Desk()
    base = os.environ.get("DSH_BASE_URL") or "http://localhost:11434"
    model = os.environ.get("MODEL") or "qwen3.8-flash"
    if not base or not model or not _model_name(model):
        desk.error = "model_unconfigured"
        return desk
    home = workspace / ".dsh-home"
    try:
        home.mkdir(mode=0o700, exist_ok=True)
        desk.client = httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=model_client_timeout(), verify=tls_verify(),
        )
        transport = make_transport(
            desk.client, responses_endpoint(base), _model_name(model), os.environ.get("DSH_API_KEY"),
            effort=os.environ.get("EFFORT") or None,
        )
        spec = ApplicationSpec(
            model_transport=transport, workspace=workspace, project_home=home,
            permission_mode="workspace-write",
        )
        desk.stack = open_application(spec)
        desk.app = await desk.stack.__aenter__()
    except ApplicationError as error:
        desk.error = error.code
        if desk.client is not None:
            await desk.client.aclose()
        desk.app = None
    return desk


async def _follow(desk, session_id):
    cursor = 0
    try:
        while True:
            page = await desk.app.invoke("observe", {"session_id": session_id, "after_event_id": cursor})
            cursor = page["cursor"]
            for frame in page["events"]:
                record(desk, frame)
            if page["is_settled"]:
                break
        result = await desk.app.invoke("wait", {"session_id": session_id})
        desk.push({"id": f"settled:{desk.turn_id}", "turn_id": desk.turn_id,
                   "kind": "settled", "state": result.get("state"), "code": result.get("code")})
    except ApplicationError as error:
        desk.error = error.code
        desk.push({"id": f"settled:{desk.turn_id}", "turn_id": desk.turn_id,
                   "kind": "settled", "state": "failed", "code": error.code})
    finally:
        desk.running = False
        desk.turn_id = None


def _images(raw):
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


async def say(text, session_id, images=()):
    desk = _desk
    if desk.app is None:
        raise ApplicationError(desk.error or "model_unconfigured")
    if desk.running:
        raise ApplicationError("session_busy")
    handle = await desk.app.start_turn(RunInput(
        prompt=text, session_id=session_id or desk.session_id, images=images,
    ))
    desk.session_id = handle.session_id
    desk.turn_id = handle.turn_id
    desk.running = True
    desk.error = None
    asyncio.create_task(_follow(desk, handle.session_id))
    return {"session_id": desk.session_id, "turn_id": desk.turn_id}


async def new_session():
    desk = _desk
    if desk.running:
        raise ApplicationError("session_busy")
    desk.session_id = None
    desk.turn_id = None
    desk.events.clear()
    desk.error = None
    return {"cleared": True}


async def answer(request_id, answers):
    if not isinstance(request_id, str) or not isinstance(answers, dict):
        raise ApplicationError("invalid_question_answers")
    if _desk.app is None:
        raise ApplicationError(_desk.error or "model_unconfigured")
    accepted = await _desk.app.invoke("respond_question", {"request_id": request_id, "answers": answers})
    return {"accepted": accepted is True}


async def decide(request_id, decision):
    if decision not in {"allow", "deny"}:
        raise ApplicationError("invalid_approval_decision")
    if _desk.app is None:
        raise ApplicationError(_desk.error or "model_unconfigured")
    accepted = await _desk.app.respond_approval(request_id, decision)
    return {"accepted": accepted is True}


async def stop():
    desk = _desk
    if desk.app is None or not desk.session_id or not desk.turn_id:
        return {"stopped": False}
    stopped = await desk.app.cancel_turn(desk.session_id, desk.turn_id)
    return {"stopped": stopped is True}


async def feed():
    desk = _desk
    return {
        "session_id": desk.session_id,
        "running": desk.running,
        "error": desk.error,
        "workspace": str(_workspace) if _workspace else "",
        "permission": desk.permission,
        "branch": _branch(_workspace),
        "events": list(desk.events),
    }


def _call(coroutine):
    return asyncio.run_coroutine_threadsafe(coroutine, _loop).result(timeout=120)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/feed":
            self._json(200, _call(feed()))
            return
        drill = resolve_drill(_workspace, path)
        if drill is not None:
            body = drill.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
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

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        path = urlparse(self.path).path
        if length > (12_000_000 if path == "/api/say" else 32_000):
            self._json(413, {"code": "payload_too_large"})
            return
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"code": "invalid_json"})
            return
        try:
            if path == "/api/say":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise ApplicationError("invalid_turn_input")
                self._json(200, _call(say(text.strip(), payload.get("session_id"), _images(payload.get("images")))))
                return
            if path == "/api/new":
                self._json(200, _call(new_session()))
                return
            if path == "/api/decide":
                self._json(200, _call(decide(payload.get("request_id"), payload.get("decision"))))
                return
            if path == "/api/answer":
                self._json(200, _call(answer(payload.get("request_id"), payload.get("answers"))))
                return
            if path == "/api/stop":
                self._json(200, _call(stop()))
                return
        except ApplicationError as error:
            self._json(409, {"code": error.code})
            return
        except Exception:
            self._json(500, {"code": "bridge_failed"})
            return
        self.send_error(404)


def main():
    global _loop, _desk, _workspace
    parser = argparse.ArgumentParser(description="侧栏接入的最小宿主")
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--port", type=int, default=4181)
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve()
    if not workspace.is_dir():
        raise SystemExit("workspace 不是目录")
    _workspace = workspace
    _loop = asyncio.new_event_loop()
    threading.Thread(target=_loop.run_forever, name="sidebar-host", daemon=True).start()
    _desk = _call(open_desk(workspace))
    server = ThreadingHTTPServer((HOST, args.port), Handler)
    print(f"侧栏示例 http://{HOST}:{args.port}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
