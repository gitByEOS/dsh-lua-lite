"""本机Agent工作台：启动已安装CLI并观察公开流，不承接智能体业务。"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit, urlunsplit
import uuid

from dsh_lua.api import ApplicationError
from dsh_lua.host.model_http import EFFORTS, bind_tls_trust, tls_context
from dsh_lua.host.project_store import workspace_project_id
from dsh_lua.host.sandbox import freeze_extra_writable_dirs


PAGE = Path(__file__).with_name("index.html")
MAX_REQUEST = 64 * 1024
MAX_FRAME = 8 * 1024 * 1024
MAX_LOG = 32 * 1024 * 1024
SEGMENT_RESERVE = 8192
_SECRET = re.compile(r"api.?key|authorization|password|secret|credential|access.?token|refresh.?token|_private", re.I)


def _is_root_session(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) is not None


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RequestError("模型列表不能跳转", 502)


def _is_loopback(hostname):
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _tags_target(base):
    if not isinstance(base, str) or not base or any(ord(char) <= 32 or char == "\\" for char in base):
        raise RequestError("模型端点无效", 502)
    try:
        url = urlsplit(base.strip())
        hostname, port = url.hostname, url.port
    except ValueError:
        raise RequestError("模型端点无效", 502) from None
    if (not hostname or url.username is not None or url.password is not None
            or url.fragment or url.query or port == 0):
        raise RequestError("模型端点无效", 502)
    allowed = url.scheme == "https" or (url.scheme == "http" and (hostname == "localhost" or _is_loopback(hostname)))
    if not allowed:
        raise RequestError("模型端点无效", 502)
    return url._replace(path=url.path.rstrip("/") + "/api/tags", query="", fragment="")


def model_names(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise RequestError("模型列表缺少 models", 502)
    names, seen = [], set()
    for item in payload["models"]:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name or len(name) > 200 or any(ord(char) <= 32 for char in name):
            continue
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def fetch_model_names(base):
    url = _tags_target(base)
    targets = [url]
    if url.scheme == "http" and url.hostname == "localhost":
        port = f":{url.port}" if url.port is not None else ""
        targets = [url._replace(netloc=host + port) for host in ("[::1]", "127.0.0.1")]
    handlers = [_NoRedirect(), urllib.request.ProxyHandler({})]
    context = tls_context()
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    for target in targets:
        request = urllib.request.Request(urlunsplit(target), method="GET")
        try:
            with opener.open(request, timeout=5) as response:
                body = response.read(1_048_577)
        except RequestError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
        if len(body) > 1_048_576:
            raise RequestError("模型列表过大", 502)
        try:
            payload = json.loads(body)
        except ValueError:
            raise RequestError("模型列表不是JSON", 502) from None
        return model_names(payload)
    raise RequestError("读不到模型列表", 502)


def public_value(value, secrets=()):
    if isinstance(value, dict):
        return {key: "[已隐藏]" if _SECRET.search(key) else public_value(item, secrets)
                for key, item in value.items()}
    if isinstance(value, list):
        return [public_value(item, secrets) for item in value]
    if not isinstance(value, str):
        return value
    for secret in secrets:
        value = value.replace(secret, "[已隐藏]")
    return re.sub(r"(?i)Bearer\s+[a-z0-9._~+/=-]+", "Bearer [已隐藏]", value)


class Run:
    def __init__(self, manager, payload, session_id, workspace, effort):
        self.manager = manager
        self.id = uuid.uuid4().hex
        self.session_id = session_id
        self.workspace = workspace
        self.effort = effort
        self.path = manager.logs / (self.id + ".jsonl")
        self.segment = 1
        self.segments = [self.path]
        self.records = []
        self.state = "running"
        self.exit_code = None
        self.is_forced = False
        self._bytes = 0
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._secrets = manager.secrets
        self._file = self.path.open("x", encoding="utf-8")
        os.chmod(self.path, 0o600)
        command = [str(manager.cli), "run", "--workspace", str(workspace),
                   "--format", "jsonl", "--permission-mode", payload["permission_mode"]]
        if payload["model"]:
            command += ["--model", payload["model"]]
        if effort:
            command += ["--effort", effort]
        if self.session_id:
            command += ["--session", self.session_id]
        if manager.config:
            command += ["--config", str(manager.config)]
        if manager.disable_team_mode:
            command += ["--disable-team-mode"]
        if manager.tls_trust:
            command += ["--tls-trust", str(manager.tls_trust)]
        for directory in manager.extra_writable_dirs:
            command += ["--extra-writable-dir", str(directory)]
        read_fd, write_fd = os.pipe()
        os.set_inheritable(read_fd, True)
        command += ["--reply-fd", str(read_fd), "--", payload["prompt"]]
        try:
            self.process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=manager.environment, start_new_session=True, pass_fds=(read_fd,),
            )
        except OSError:
            os.close(read_fd)
            os.close(write_fd)
            self._file.close()
            raise RequestError("无法启动已安装CLI，请检查命令路径", 500) from None
        os.close(read_fd)
        self._reply = os.fdopen(write_fd, "w", encoding="utf-8")
        self._reply_lock = threading.Lock()
        self.append("bridge", {"kind": "run_started", "run_id": self.id,
                               "workspace": str(workspace), "model": payload["model"],
                               "permission_mode": payload["permission_mode"],
                               **({} if not effort else {"effort": effort}),
                               **({} if self.session_id is None else {"session_id": self.session_id})})
        self.thread = threading.Thread(target=self._collect, daemon=True)
        self.thread.start()

    def append(self, channel, frame):
        with self._lock:
            record, line, size = self._encoded(channel, frame)
            if size > MAX_LOG - SEGMENT_RESERVE:
                raise RequestError("单帧无法写入一段完整日志，运行已停止，当前日志不完整")
            if self._bytes + size > MAX_LOG - SEGMENT_RESERVE:
                self._rotate_locked()
            self._commit_locked(record, line, size)

    def _encoded(self, channel, frame):
        record = {"arrival_index": len(self.records), "received_at": time.time_ns() // 1_000_000,
                  "channel": channel, "frame": public_value(frame, self._secrets)}
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        return record, line, len(line.encode("utf-8"))

    def _commit_locked(self, record, line, size):
        self._file.write(line)
        self._file.flush()
        self._bytes += size
        self.records.append(record)
        if record["channel"] == "bridge" and record["frame"].get("kind") == "bridge_error":
            self.state = "stopping"

    def _rotate_locked(self):
        """封存当前段并打开下一段。段满不停止 CLI。"""
        seal, seal_line, seal_size = self._encoded("bridge", {
            "kind": "log_segment", "segment": self.segment, "closed": True,
        })
        if self._bytes + seal_size > MAX_LOG:
            raise RequestError("日志段无法封存，运行已停止，当前日志不完整")
        self._commit_locked(seal, seal_line, seal_size)
        self._file.close()
        self.segment += 1
        self.path = self.path.with_name(f"{self.id}-{self.segment}.jsonl")
        self.segments.append(self.path)
        self._file = self.path.open("x", encoding="utf-8")
        os.chmod(self.path, 0o600)
        self._bytes = 0
        opener, opener_line, opener_size = self._encoded("bridge", {
            "kind": "log_segment", "segment": self.segment, "continued": True,
        })
        self._commit_locked(opener, opener_line, opener_size)

    def log_bytes(self):
        with self._lock:
            self._file.flush()
            return b"".join(path.read_bytes() for path in self.segments)

    def _read(self, pipe, channel):
        try:
            while line := pipe.readline(MAX_FRAME + 1):
                if len(line) > MAX_FRAME:
                    raise RequestError("单帧超过8MiB，运行已停止，当前日志不完整")
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                frame = {"kind": "diagnostic", "text": text}
                if channel == "stdout":
                    try:
                        frame = json.loads(text)
                        if not isinstance(frame, dict):
                            raise ValueError
                    except (ValueError, RecursionError):
                        raise RequestError("CLI输出不是JSONL对象，运行已停止") from None
                if channel == "stdout":
                    self._remember_root(frame)
                self.append(channel, frame)
        except (RequestError, OSError) as error:
            # 单帧无法保存或输出损坏时停进程。段满会换文件，不走这里。
            self.append("bridge", {"kind": "bridge_error", "text": str(error)})
            self.signal(signal.SIGKILL)
        finally:
            pipe.close()

    def _collect(self):
        readers = [threading.Thread(target=self._read, args=(pipe, channel), daemon=True)
                   for pipe, channel in ((self.process.stdout, "stdout"), (self.process.stderr, "stderr"))]
        for reader in readers:
            reader.start()
        code = self.process.wait()
        self._close_reply()
        for reader in readers:
            reader.join()
        self.append("bridge", {"kind": "process_exit", "exit_code": code, "is_forced": self.is_forced})
        with self._lock:
            self.exit_code = code
            self.state = "finished"
            self._file.close()

    def signal(self, number):
        try:
            os.killpg(self.process.pid, number)
        except ProcessLookupError:
            pass

    def _close_reply(self):
        with self._reply_lock:
            reply = self._reply
            self._reply = None
        if reply is None:
            return
        try:
            reply.close()
        except OSError:
            pass

    def reply(self, payload):
        if self.state == "finished":
            raise RequestError("这一运行已经结束", 409)
        if not isinstance(payload, dict):
            raise RequestError("答复必须是JSON对象")
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 200 or "\x00" in request_id:
            raise RequestError("答复缺少请求标识")
        decision = payload.get("decision", None)
        answers = payload.get("answers", None)
        if (decision is None) == (answers is None):
            raise RequestError("答复只能是批准决定或问题答案")
        if decision is not None:
            if decision not in {"allow", "deny"} or set(payload) - {"request_id", "decision"}:
                raise RequestError("批准决定只能是允许或拒绝")
            body = {"request_id": request_id, "decision": decision}
        else:
            if not isinstance(answers, dict) or set(payload) - {"request_id", "answers"}:
                raise RequestError("问题答案无效")
            body = {"request_id": request_id, "answers": answers}
        line = json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._reply_lock:
            if self._reply is None or self.state == "finished":
                raise RequestError("这一运行已经结束", 409)
            try:
                self._reply.write(line)
                self._reply.flush()
            except OSError:
                raise RequestError("无法把答复送进这次运行", 409) from None
        return {"run_id": self.id}

    def stop(self):
        with self._stop_lock:
            self._close_reply()
            if self.process.poll() is not None:
                return
            self.signal(signal.SIGINT)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.is_forced = True
                self.signal(signal.SIGTERM)
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.signal(signal.SIGKILL)
                    self.process.wait(timeout=2)

    def _remember_root(self, frame):
        """只登记本次接纳的根会话。子会话不能拿来续跑。"""
        if frame.get("kind") != "accepted":
            return
        session_id = frame.get("session_id")
        if session_id != frame.get("root_session_id") or not _is_root_session(session_id):
            return
        with self.manager._lock:
            if self.session_id is None:
                self.session_id = session_id
            self.manager.roots.setdefault(session_id, self.workspace)

    def snapshot(self, after):
        with self._lock:
            records = self.records[after:after + 500]
            return {"run_id": self.id, "session_id": self.session_id,
                    "workspace": str(self.workspace), "records": records,
                    "cursor": after + len(records), "state": self.state,
                    "exit_code": self.exit_code, "total": len(self.records)}


class Manager:
    def __init__(self, cli, workspace, logs, config=None, environment=None,
                 extra_writable_dirs=(), disable_team_mode=False, tls_trust=None):
        self.cli = Path(cli).expanduser().resolve(strict=True)
        self.workspace = Path(workspace).expanduser().resolve(strict=True)
        if not self.cli.is_file() or not os.access(self.cli, os.X_OK) or not self.workspace.is_dir():
            raise ValueError("请指定可执行的已安装CLI和有效工作区")
        self.config = Path(config).expanduser().resolve(strict=True) if config else None
        if self.config and not self.config.is_file():
            raise ValueError("装配文件必须是普通文件")
        try:
            self.extra_writable_dirs = freeze_extra_writable_dirs(tuple(extra_writable_dirs or ()))
        except ApplicationError:
            raise ValueError("额外可写目录必须是已存在的物理目录") from None
        self.disable_team_mode = bool(disable_team_mode)
        self.tls_trust = Path(tls_trust).expanduser() if tls_trust else None
        self.logs = Path(logs).expanduser().resolve()
        self.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.environment = dict(os.environ if environment is None else environment)
        self.environment.pop("PYTHONPATH", None)
        self.environment.setdefault("DSH_LUA_HOME", str(self.logs / "home"))
        self.secrets = tuple(value for key, value in self.environment.items()
                             if _SECRET.search(key) and len(value) >= 4)
        self.runs = {}
        self.roots = {}
        self._lock = threading.Lock()

    def _directory(self, value):
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.workspace / path
        path = path.resolve()
        if not path.is_dir():
            raise RequestError("工作区不是可访问的目录")
        return path

    def settings(self):
        with self._lock:
            runs = list(self.runs.values())
            sessions = [{"session_id": session_id, "workspace": str(path)}
                        for session_id, path in self.roots.items()]
        return {"cli": str(self.cli), "workspace": str(self.workspace),
                "config": str(self.config) if self.config else None,
                "model": self.environment.get("MODEL", ""),
                "effort": self.environment.get("EFFORT") or "",
                "sessions": sessions,
                "runs": [run.snapshot(0) | {"records": []} for run in runs]}

    def _library_roots(self, workspace):
        """向已安装 CLI 要这个工作区项目库里的根会话。项目不存在就是空名单。"""
        project_id = workspace_project_id(str(workspace))
        command = [str(self.cli), "history", "list", "--project", project_id, "--format", "jsonl"]
        try:
            completed = subprocess.run(
                command, cwd=workspace, env=self.environment,
                capture_output=True, text=True, timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RequestError("读不到项目会话", 502) from error
        found = None
        code = None
        for line in completed.stdout.splitlines():
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if not isinstance(frame, dict) or frame.get("kind") != "result":
                continue
            code = frame.get("code")
            found = frame.get("sessions") if frame.get("state") == "succeeded" else None
        if code == "project_not_found":
            return {}
        if not isinstance(found, list):
            raise RequestError("读不到项目会话", 502)
        roots = {}
        for header in found:
            if not isinstance(header, dict) or header.get("depth") != 0:
                continue
            session_id = header.get("session_id")
            if session_id != header.get("root_session_id") or not _is_root_session(session_id):
                continue
            title = header.get("title")
            roots[session_id] = (workspace, title if isinstance(title, str) else "")
        return roots

    def library(self, raw_workspace=""):
        workspace = self._directory(raw_workspace) if raw_workspace else self.workspace
        roots = self._library_roots(workspace)
        return {"sessions": [{"session_id": session_id, "workspace": str(path), "title": title}
                             for session_id, (path, title) in roots.items()]}

    def catalog(self):
        from dsh_lua.host.project_store import list_registered_projects
        home = self.environment.get("DSH_LUA_HOME", "")
        sessions = []
        try:
            projects = list_registered_projects(home)
        except (OSError, ValueError, ApplicationError):
            return {"sessions": sessions}
        for info in projects:
            workspace = info.get("workspace_path")
            if not isinstance(workspace, str):
                continue
            try:
                roots = self._library_roots(Path(workspace))
            except RequestError:
                continue
            for session_id, (path, title) in roots.items():
                sessions.append({"session_id": session_id, "workspace": str(path), "title": title})
        return {"sessions": sessions}

    def models(self):
        base = self.environment.get("DSH_BASE_URL", "")
        if not str(base).strip():
            raise RequestError("未配置模型端点", 502)
        return {"models": fetch_model_names(str(base).strip())}

    def start(self, payload):
        fields = {"prompt", "model", "permission_mode"}
        if not isinstance(payload, dict) or not fields <= set(payload) <= fields | {"session_id", "effort", "workspace"}:
            raise RequestError("请提供提示词、模型与权限")
        if any(not isinstance(value, str) or "\x00" in value for value in payload.values()):
            raise RequestError("运行参数必须是有效文本")
        if not payload["prompt"].strip() or len(payload["prompt"]) > 32_000 or len(payload["model"]) > 300:
            raise RequestError("提示词不能为空，且必须在长度限制内")
        if payload["permission_mode"] not in {"read-only", "workspace-write"}:
            raise RequestError("只允许只读或工作区可写权限")
        effort = payload.get("effort", "")
        if effort not in ("", *EFFORTS):
            raise RequestError("推理档位无效")
        session_id = payload.get("session_id", "")
        if session_id == "":
            session_id = None
        elif not _is_root_session(session_id):
            raise RequestError("会话标识无效")
        raw_workspace = payload.get("workspace", "")
        with self._lock:
            remembered = None if session_id is None else self.roots.get(session_id)
            busy = session_id is not None and any(
                run.session_id == session_id and run.state != "finished" for run in self.runs.values())
        if busy:
            raise RequestError("这一会话仍有运行尚未结束，请先停止或等待", 409)
        if session_id is None:
            workspace = self._directory(raw_workspace) if raw_workspace else self.workspace
        elif remembered is not None:
            workspace = remembered
            if raw_workspace and self._directory(raw_workspace) != workspace:
                raise RequestError("这一会话的工作区已经固定")
        else:
            workspace = self._directory(raw_workspace) if raw_workspace else self.workspace
            if session_id not in self._library_roots(workspace):
                raise RequestError("只能续该工作区项目库里的根会话")
        with self._lock:
            if session_id is not None and any(
                    run.session_id == session_id and run.state != "finished" for run in self.runs.values()):
                raise RequestError("这一会话仍有运行尚未结束，请先停止或等待", 409)
            if session_id is not None and session_id in self.roots and self.roots[session_id] != workspace:
                raise RequestError("这一会话的工作区已经固定")
            run = Run(self, payload, session_id, workspace, effort)
            self.runs[run.id] = run
            return {"run_id": run.id}

    def require(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier) or identifier not in self.runs:
            raise RequestError("找不到本进程的运行记录", 404)
        return self.runs[identifier]

    def close(self):
        for run in list(self.runs.values()):
            run.stop()
            run.thread.join(timeout=10)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentWorkbench/1"

    def log_message(self, *args):
        pass

    def reply(self, status, data, content_type="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def guard(self, mutation=False):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host:
            raise RequestError("仅允许本机同源访问", 403)
        origin = self.headers.get("Origin")
        if origin is not None and origin != "http://" + host:
            raise RequestError("拒绝跨站访问", 403)
        if mutation and self.headers.get("X-Agent-Workbench") != "1":
            raise RequestError("请从工作台发起操作", 403)

    def do_GET(self):
        try:
            self.guard()
            url = urlsplit(self.path)
            if url.path in {"/", "/index.html"}:
                self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                return
            if url.path == "/api/settings":
                self.reply(200, self.server.manager.settings())
                return
            if url.path == "/api/models":
                self.reply(200, self.server.manager.models())
                return
            if url.path == "/api/sessions":
                query = parse_qs(url.query)
                if query.get("catalog", ["0"])[0] == "1":
                    self.reply(200, self.server.manager.catalog())
                    return
                raw = query.get("workspace", [""])[0]
                self.reply(200, self.server.manager.library(raw))
                return
            match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/(events|log)", url.path)
            if not match:
                raise RequestError("页面或记录不存在", 404)
            run = self.server.manager.require(match[1])
            if match[2] == "log":
                self.reply(200, run.log_bytes(), "application/x-ndjson; charset=utf-8")
                return
            try:
                after = int(parse_qs(url.query).get("after", ["0"])[0])
            except ValueError:
                raise RequestError("日志游标必须是非负整数") from None
            if after < 0 or after > len(run.records):
                raise RequestError("日志游标超出范围")
            self.reply(200, run.snapshot(after))
        except RequestError as error:
            self.reply(error.status, {"error": str(error)})

    def do_POST(self):
        try:
            self.guard(mutation=True)
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or not 0 < int(length) <= MAX_REQUEST:
                raise RequestError("请求大小必须在64KiB内", 413)
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise RequestError("仅接受JSON请求")
            try:
                payload = json.loads(self.rfile.read(int(length)))
            except (ValueError, RecursionError):
                raise RequestError("请求不是有效JSON") from None
            if self.path == "/api/run":
                self.reply(201, self.server.manager.start(payload))
                return
            match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/reply", self.path)
            if match:
                self.reply(200, self.server.manager.require(match[1]).reply(payload))
                return
            match = re.fullmatch(r"/api/runs/([a-f0-9]{32})/stop", self.path)
            if not match or payload != {}:
                raise RequestError("操作不存在", 404)
            run = self.server.manager.require(match[1])
            run.stop()
            self.reply(200, {"run_id": run.id, "is_forced": run.is_forced})
        except RequestError as error:
            self.reply(error.status, {"error": str(error)})


class WorkbenchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, manager, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.manager = manager

    def server_close(self):
        self.manager.close()
        super().server_close()


def _parser():
    parser = argparse.ArgumentParser(prog="dsh-lua-workbench", description="在浏览器运行任务并检查逐步上下文")
    parser.add_argument("--cli", type=Path, default=Path(sys.executable).with_name("dsh-lua"),
                        help="固定的CLI路径，默认同一安装环境")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="任务所在工作区")
    parser.add_argument("--config", type=Path, help="固定的显式JSON装配文件")
    parser.add_argument("--extra-writable-dir", type=Path, action="append", default=[],
                        help="可写档额外允许写入的目录，可重复指定")
    parser.add_argument("--disable-team-mode", action="store_true", help="关闭团队模式，已存开启的会话也关掉")
    parser.add_argument("--tls-trust", type=Path, default=None, help="额外 TLS CA 文件，覆盖 DSH_TLS_TRUST")
    parser.add_argument("--logs", type=Path, default=Path(".claude/agent-workbench"), help="公开日志保存目录")
    parser.add_argument("--port", type=int, default=0, help="本机监听端口，默认自动分配")
    return parser


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        bind_tls_trust(args.tls_trust)
        manager = Manager(args.cli, args.workspace, args.logs, args.config,
                          extra_writable_dirs=args.extra_writable_dir,
                          disable_team_mode=args.disable_team_mode,
                          tls_trust=args.tls_trust)
        with WorkbenchServer(manager, args.port) as server:
            print(f"打开 http://127.0.0.1:{server.server_port}/", flush=True)
            print("默认只读；模型及凭据继承启动环境，Ctrl+C停止本工作台启动的运行", flush=True)
            server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        return 0
    except ApplicationError as error:
        parser.error(error.code)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
