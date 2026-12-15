"""项目登记、写锁与追加式 SQLite 存储，不解释业务事件。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
import uuid
import _sqlite3

from dsh_lua.api import ApplicationError
from dsh_lua.host.asset_store import (
    AssetStore, ensure_directory, home_path, identifier, open_private, private_stat,
    project_path, sync_directory, sync_file, checked_database_objects, _database_identity,
)
from dsh_lua.host.transcript_export import export_transcript


def workspace_project_id(workspace):
    """工作区绝对路径变成项目目录名：斜杠改成横线，去掉开头的分隔符。"""
    if not workspace:
        return "unbound"
    text = workspace[1:] if workspace.startswith("/") else workspace
    slug = "".join(char if char.isalnum() or char in "_-" else "-" for char in text.replace("/", "-"))
    slug = slug.strip("-") or "workspace"
    if not slug[0].isalnum():
        slug = "w" + slug
    return slug[:128]


_VERSION = 1
# 新项目发布后仍是回滚日志，切到 WAL 前会短暂独占。扫描时零等待会把兄弟项目的这扇窗口报成存储失败。
_BUSY_TIMEOUT_SECONDS = 1
_HEADER_FIELDS = {
    "session_id", "root_session_id", "depth", "parent_session_id", "parent_turn_id",
    "parent_call_id", "run_id", "child_turn_id", "name", "description", "prompt",
    "permission_mode", "created_at",
}
_PARENT_FIELDS = ("parent_session_id", "parent_turn_id", "parent_call_id", "run_id")
_CHILD_FIELDS = ("child_turn_id", "name", "description", "prompt")
_QUERY_FIELDS = {
    "list_sessions": ({"project_id"}, set()),
    "read_session": ({"project_id", "session_id"}, set()),
    "read_events": ({"project_id", "session_id"}, {"after_seq", "limit"}),
    "read_tree_events": ({"project_id", "root_session_id"}, {"after_event_id", "limit"}),
    "export_transcript": ({"project_id", "root_session_id", "max_bytes"}, set()),
}
_SCHEMA = """
CREATE TABLE project (
    project_id TEXT PRIMARY KEY,
    workspace_path TEXT UNIQUE
);
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    root_session_id TEXT NOT NULL REFERENCES sessions(session_id) DEFERRABLE INITIALLY DEFERRED,
    depth INTEGER NOT NULL CHECK(depth IN (0, 1)),
    parent_session_id TEXT REFERENCES sessions(session_id) DEFERRABLE INITIALLY DEFERRED,
    parent_turn_id TEXT,
    parent_call_id TEXT,
    run_id TEXT UNIQUE,
    header TEXT NOT NULL,
    UNIQUE(parent_session_id, parent_turn_id, parent_call_id)
);
CREATE INDEX sessions_root ON sessions(root_session_id);
CREATE TABLE events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    root_session_id TEXT NOT NULL REFERENCES sessions(session_id),
    seq INTEGER NOT NULL CHECK(seq > 0),
    event_key TEXT UNIQUE,
    body TEXT NOT NULL,
    UNIQUE(session_id, seq)
);
CREATE INDEX events_root ON events(root_session_id, event_id);
CREATE TABLE asset_refs (
    event_id INTEGER NOT NULL REFERENCES events(event_id),
    digest TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    PRIMARY KEY(event_id, digest)
);
"""


def _encode(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ApplicationError("invalid_request") from None


def _decode(value):
    try:
        return json.loads(value)
    except (TypeError, ValueError, RecursionError):
        raise ApplicationError("storage_corrupt") from None


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ApplicationError("invalid_request")
    return value


def _sqlite_error(error):
    if isinstance(error, sqlite3.IntegrityError):
        return ApplicationError("storage_conflict")
    if isinstance(error, sqlite3.DatabaseError) and getattr(error, "sqlite_errorcode", None) in {
        sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB,
    }:
        return ApplicationError("storage_corrupt")
    return ApplicationError("storage_error")


def _validate_options(value):
    if not isinstance(value, dict):
        raise ApplicationError("invalid_request")
    forbidden = {"authorization", "api_key", "apikey", "token", "access_token", "secret",
                 "password", "headers", "base_url", "endpoint", "credentials"}
    if any(str(key).lower().replace("-", "_") in forbidden for key in value):
        raise ApplicationError("invalid_request")


def _check_database_files(project):
    private_stat(project / "state.sqlite3")
    for suffix in ("-wal", "-shm", "-journal"):
        path = project / ("state.sqlite3" + suffix)
        try:
            private_stat(path)
        except FileNotFoundError:
            pass


def _libpython_path():
    class DlInfo(ctypes.Structure):
        _fields_ = [("dli_fname", ctypes.c_char_p), ("dli_fbase", ctypes.c_void_p),
                    ("dli_sname", ctypes.c_char_p), ("dli_saddr", ctypes.c_void_p)]

    info = DlInfo()
    libc = ctypes.CDLL(None)
    libc.dladdr.argtypes = (ctypes.c_void_p, ctypes.POINTER(DlInfo))
    libc.dladdr.restype = ctypes.c_int
    if libc.dladdr(ctypes.pythonapi.Py_GetVersion, ctypes.byref(info)) == 0 or not info.dli_fname:
        raise ApplicationError("invalid_storage_path")
    return os.fsdecode(info.dli_fname)


def _image_slide(image):
    wanted = os.path.realpath(image)
    libc = ctypes.CDLL(None)
    libc._dyld_image_count.restype = ctypes.c_uint32
    libc._dyld_get_image_name.argtypes = (ctypes.c_uint32,)
    libc._dyld_get_image_name.restype = ctypes.c_char_p
    libc._dyld_get_image_vmaddr_slide.argtypes = (ctypes.c_uint32,)
    libc._dyld_get_image_vmaddr_slide.restype = ctypes.c_long
    for index in range(libc._dyld_image_count()):
        name = libc._dyld_get_image_name(index)
        if name and os.path.realpath(os.fsdecode(name)) == wanted:
            return libc._dyld_get_image_vmaddr_slide(index)
    raise ApplicationError("invalid_storage_path")


def _linked_sqlite_file_control():
    """内置 SQLite 不导出符号时，从已加载的 libpython 取同一份 file_control。"""
    data = Path(_libpython_path()).read_bytes()
    if data[:4] != b"\xcf\xfa\xed\xfe":
        raise ApplicationError("invalid_storage_path")
    ncmds = struct.unpack_from("<I", data, 16)[0]
    offset = 32
    symoff = nsyms = stroff = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, offset)
        if cmd == 2:
            _, _, symoff, nsyms, stroff, _ = struct.unpack_from("<IIIIII", data, offset)
            break
        if cmdsize < 8:
            raise ApplicationError("invalid_storage_path")
        offset += cmdsize
    if symoff is None:
        raise ApplicationError("invalid_storage_path")
    for index in range(nsyms):
        n_strx, _, _, _, n_value = struct.unpack_from("<IBBHQ", data, symoff + index * 16)
        start = stroff + n_strx
        if data[start:data.find(b"\0", start)] == b"_sqlite3_file_control":
            address = n_value + _image_slide(_libpython_path())
            return ctypes.CFUNCTYPE(
                ctypes.c_int, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)(address)
    raise ApplicationError("invalid_storage_path")


def _sqlite_file_control():
    cached = getattr(_sqlite_file_control, "call", None)
    if cached is not None:
        return cached
    location = getattr(_sqlite3, "__file__", None)
    if location:
        try:
            library = ctypes.CDLL(location, mode=os.RTLD_NOLOAD)
        except OSError:
            raise ApplicationError("invalid_storage_path") from None
        function = library.sqlite3_file_control
        function.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        function.restype = ctypes.c_int
        _sqlite_file_control.owner = library
    else:
        function = _linked_sqlite_file_control()
    _sqlite_file_control.call = function
    return function


def _opened_database_identity(connection):
    """连接实际持有的数据库对象。路径换回后，不能再凭路径判断。"""
    database = ctypes.cast(
        id(connection) + 2 * ctypes.sizeof(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)).contents.value
    if not database:
        raise ApplicationError("invalid_storage_path")
    opened = ctypes.c_void_p()
    if _sqlite_file_control()(database, b"main", 7, ctypes.byref(opened)) != 0 or not opened.value:
        raise ApplicationError("invalid_storage_path")
    try:
        metadata = os.fstat(ctypes.c_int.from_address(opened.value + 3 * ctypes.sizeof(ctypes.c_void_p)).value)
    except OSError:
        raise ApplicationError("invalid_storage_path") from None
    return _database_identity(metadata, is_directory=False)


def _open_database(project, *, is_read_only):
    mode = "ro" if is_read_only else "rw"
    connection = None
    try:
        with checked_database_objects(project) as (verify, expected):
            _check_database_files(project)
            connection = sqlite3.connect((project / "state.sqlite3").as_uri() + f"?mode={mode}", uri=True,
                                        isolation_level=None, timeout=_BUSY_TIMEOUT_SECONDS)
            verify()
            if _opened_database_identity(connection) != expected:
                raise ApplicationError("invalid_storage_path")
            _check_database_files(project)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        if is_read_only:
            connection.execute("PRAGMA query_only=ON")
        else:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA fullfsync=ON")
            connection.execute("PRAGMA checkpoint_fullfsync=ON")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != _VERSION:
            raise ApplicationError("unsupported_storage_version")
        return connection
    except BaseException:
        if connection is not None:
            connection.close()
        raise


def list_registered_projects(home):
    """列出这个 home 里已登记的项目。损坏项跳过，不跟随符号链接。"""
    home = home_path(home)
    projects = home / "projects"
    try:
        private_stat(projects, is_directory=True)
    except FileNotFoundError:
        return []
    found = []
    for path in sorted(projects.iterdir()):
        if path.name.startswith("."):
            continue
        try:
            identifier(path.name)
            private_stat(path, is_directory=True)
            with _read_project(home, path.name) as (connection, _):
                info = _metadata(connection, path.name)
        except ApplicationError:
            continue
        except (FileNotFoundError, OSError):
            continue
        if isinstance(info.get("workspace_path"), str):
            found.append(info)
    return found


def _metadata(connection, project_id):
    rows = connection.execute("SELECT project_id, workspace_path FROM project").fetchall()
    if len(rows) != 1 or rows[0]["project_id"] != project_id:
        raise ApplicationError("storage_corrupt")
    workspace = rows[0]["workspace_path"]
    if workspace is not None and (not isinstance(workspace, str) or not Path(workspace).is_absolute()):
        raise ApplicationError("storage_corrupt")
    return dict(rows[0])


@contextmanager
def _read_project(home, project_id):
    project = project_path(home, project_id)
    connection = None
    try:
        connection = _open_database(project, is_read_only=True)
        connection.execute("BEGIN")
        _metadata(connection, project_id)
        yield connection, project
    except FileNotFoundError:
        raise ApplicationError("storage_corrupt") from None
    finally:
        if connection is not None:
            connection.close()


def _display_title(text):
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:80]


def _session_title(connection, session_id):
    for row in connection.execute("SELECT body FROM events WHERE session_id=? ORDER BY seq", (session_id,)):
        body = _decode(row["body"])
        if not isinstance(body, dict) or body.get("kind") != "input":
            continue
        title = _display_title(body.get("text"))
        if title:
            return title
    return ""


def _stored_header(row):
    header = _decode(row["header"])
    if not isinstance(header, dict):
        raise ApplicationError("storage_corrupt")
    for field in ("session_id", "root_session_id", "depth", "parent_session_id",
                  "parent_turn_id", "parent_call_id", "run_id"):
        if header.get(field) != row[field]:
            raise ApplicationError("storage_corrupt")
    try:
        identifier(header["session_id"])
        identifier(header["root_session_id"])
    except ApplicationError:
        raise ApplicationError("storage_corrupt") from None
    return header


def _header(connection, session_id):
    row = connection.execute("SELECT * FROM sessions WHERE session_id=?", (identifier(session_id),)).fetchone()
    if row is None:
        raise ApplicationError("session_not_found")
    return _stored_header(row)


def _root(connection, root_session_id):
    header = _header(connection, root_session_id)
    if header["depth"] != 0 or header["root_session_id"] != root_session_id:
        raise ApplicationError("subagent_not_resumable")
    return header


def _event(row):
    body = _decode(row["body"])
    if (not isinstance(body, dict) or body.get("session_id") != row["session_id"]
            or body.get("root_session_id") != row["root_session_id"]
            or "event_id" in body or "seq" in body):
        raise ApplicationError("storage_corrupt")
    return {**body, "event_id": row["event_id"], "seq": row["seq"]}


def _public_event(event):
    return {key: value for key, value in event.items() if key not in ("_private", "event_key")}


def _tree(connection, root_session_id):
    _root(connection, root_session_id)
    headers = [_stored_header(row) for row in connection.execute(
        "SELECT * FROM sessions WHERE root_session_id=? ORDER BY depth, session_id", (root_session_id,))]
    events = [_event(row) for row in connection.execute(
        "SELECT * FROM events WHERE root_session_id=? ORDER BY event_id", (root_session_id,))]
    return {"headers": headers, "events": events}


async def _settle(future):
    """线程不可取消，先回收真实结果再交还调用方取消。"""
    cancellation = None
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError as error:
            cancellation = error
        except BaseException:
            break
    try:
        result = future.result()
    except Exception as error:
        if cancellation is not None:
            raise BaseExceptionGroup("存储等待取消且实际操作失败", [cancellation, error]) from None
        raise
    if cancellation is not None:
        raise cancellation
    return result


class ProjectStore:
    """单宿主单线程连接；构造与只读查询不会登记执行项目。"""

    def __init__(self, home: Path | None = None, workspace: Path | None = None):
        self.home = home_path(home)
        self.workspace = workspace
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="project-store")
        self._connection = None
        self._project = None
        self._info = None
        self._writer = None
        self._state = "open"
        self._close_task = None
        self._handles = {}
        self._session_writers = {}
        self._has_direct_writer = False
        self._is_dirty = False

    async def _run(self, operation, *arguments):
        if self._state == "closed" or self._close_task is not None:
            raise ApplicationError("storage_closed")
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self._executor, self._guarded, operation, arguments)
        return await _settle(future)

    @staticmethod
    def _guarded(operation, arguments):
        try:
            return operation(*arguments)
        except sqlite3.Error as error:
            raise _sqlite_error(error) from None
        except OSError:
            raise ApplicationError("storage_error") from None

    async def info(self):
        return await self._run(self._bind)

    async def acquire(self):
        return await self._run(self._acquire)

    async def append(self, headers, events):
        headers, events = _decode(_encode([headers, events]))
        return await self._run(self._append, headers, events)

    async def flush(self):
        await self._run(self._flush)

    async def load_tree(self, root_session_id):
        return await self._run(self._load_tree, root_session_id)

    async def query(self, operation, payload):
        return await self._run(self._query, operation, payload)

    async def read_asset(self, project_id, digest):
        return await self._run(self._read_asset, project_id, digest)

    async def append_batch(self, events):
        return await self._run(self._append_claimed_batch, _decode(_encode(events)))

    async def service(self, operation, payload):
        return await self._run(self._service, operation, _decode(_encode(payload)))

    async def handle(self, operation, payload):
        return await self._run(self._handle, operation, _decode(_encode(payload)))

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._finish_close())
        await _settle(self._close_task)

    async def _finish_close(self):
        try:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(self._executor, self._guarded, self._close, ())
        finally:
            self._state = "closed"
            self._executor.shutdown(wait=False)

    def _assert_writable(self):
        if self._state == "unknown":
            raise ApplicationError("storage_result_unknown")
        if self._state == "closed":
            raise ApplicationError("storage_closed")

    def _workspace_path(self):
        if self.workspace is None:
            return None
        try:
            workspace = Path(self.workspace).expanduser().resolve(strict=True)
        except (OSError, RuntimeError, TypeError, ValueError):
            raise ApplicationError("invalid_workspace") from None
        if not workspace.is_dir():
            raise ApplicationError("invalid_workspace")
        return str(workspace)

    def _bind(self):
        self._assert_writable()
        if self._info is not None:
            return dict(self._info)
        try:
            return self._bind_workspace()
        except OSError:
            self._state = "unknown"
            raise ApplicationError("storage_result_unknown") from None

    def _bind_workspace(self):
        workspace = self._workspace_path()
        self.home.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        ensure_directory(self.home)
        projects = ensure_directory(self.home / "projects")
        descriptor = open_private(projects / ".registry.lock", os.O_RDWR, create=True)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            info = self._find_workspace(projects, workspace)
            if info is None:
                info = self._register(projects, workspace)
            self._info = info
            self._project = project_path(self.home, info["project_id"])
            return dict(info)
        finally:
            os.close(descriptor)

    def _find_workspace(self, projects, workspace):
        found = None
        for path in sorted(projects.iterdir()):
            if path.name.startswith("."):
                continue
            try:
                identifier(path.name)
                private_stat(path, is_directory=True)
                with _read_project(self.home, path.name) as (connection, _):
                    info = _metadata(connection, path.name)
            except (FileNotFoundError, ApplicationError) as error:
                if isinstance(error, ApplicationError) and error.code == "unsupported_storage_version":
                    raise
                raise ApplicationError("storage_corrupt") from None
            if info["workspace_path"] == workspace:
                if found is not None:
                    raise ApplicationError("storage_corrupt")
                found = info
        return found

    def _register(self, projects, workspace):
        project_id = workspace_project_id(workspace)
        if (projects / project_id).exists():
            digest = hashlib.sha256((workspace or "").encode()).hexdigest()[:12]
            project_id = f"{project_id[:115]}-{digest}"
        staging_root = ensure_directory(projects / ".staging")
        staging = ensure_directory(staging_root / project_id)
        descriptor = open_private(staging / "state.sqlite3", os.O_RDWR | os.O_EXCL, create=True)
        os.close(descriptor)
        connection = sqlite3.connect(staging / "state.sqlite3", isolation_level=None)
        try:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA fullfsync=ON")
            connection.executescript("BEGIN;" + _SCHEMA)
            connection.execute("INSERT INTO project VALUES (?, ?)", (project_id, workspace))
            connection.execute(f"PRAGMA user_version={_VERSION}")
            connection.execute("COMMIT")
        finally:
            connection.close()
        descriptor = open_private(staging / ".writer.lock", os.O_RDWR, create=True)
        sync_file(descriptor)
        os.close(descriptor)
        sync_directory(staging)
        os.rename(staging, projects / project_id)
        try:
            sync_directory(projects)
            sync_directory(staging_root)
        except OSError:
            self._state = "unknown"
            raise ApplicationError("storage_result_unknown") from None
        return {"project_id": project_id, "workspace_path": workspace}

    def _existing_binding(self):
        if self._info is not None:
            return dict(self._info)
        try:
            private_stat(self.home, is_directory=True)
            projects = self.home / "projects"
            private_stat(projects, is_directory=True)
        except FileNotFoundError:
            return None
        info = self._find_workspace(projects, self._workspace_path())
        if info is not None:
            self._info = info
            self._project = project_path(self.home, info["project_id"])
        return info

    def _service(self, operation, payload):
        fields = {"create": {"header"}, "open": {"session_id", "access", "options"},
                  "stat": {"session_id", "options"}, "list": {"options"}}
        if operation not in fields or not isinstance(payload, dict) or payload.keys() - fields[operation]:
            raise ApplicationError("invalid_request")
        options = payload.get("options")
        if options is not None and options != {}:
            raise ApplicationError("invalid_request")
        if operation in ("open", "stat"):
            identifier(payload.get("session_id"))
        if operation == "create":
            return self._create_handle(payload.get("header"))
        if operation == "open":
            return self._open_handle(payload.get("session_id"), payload.get("access"))
        info = self._existing_binding()
        if info is None:
            return [] if operation == "list" else None
        with self._query_connection(info["project_id"]) as (connection, _):
            if operation == "list":
                return [self._session_stat(connection, row["session_id"]) for row in connection.execute(
                    "SELECT session_id FROM sessions ORDER BY session_id")]
            identifier(payload.get("session_id"))
            return self._session_stat(connection, payload["session_id"])

    @staticmethod
    def _session_stat(connection, session_id):
        row = connection.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return None
        count = connection.execute("SELECT COUNT(*) FROM events WHERE session_id=?", (session_id,)).fetchone()[0]
        return {"header": _stored_header(row), "event_count": count}

    def _claim_handle(self, header, access):
        session_id = header["session_id"]
        if access == "write" and session_id in self._session_writers:
            raise ApplicationError("session_already_owned")
        handle_id = uuid.uuid4().hex
        self._handles[handle_id] = {"id": session_id, "header": header, "access": access,
                                    "state": "open", "project_id": self._info["project_id"]}
        if access == "write":
            self._session_writers[session_id] = handle_id
        return {"handle_id": handle_id, "id": session_id, "header": header, "access": access}

    def _create_handle(self, header):
        if not isinstance(header, dict):
            raise ApplicationError("invalid_request")
        identifier(header.get("session_id"))
        self._acquire()
        try:
            if self._session_stat(self._connection, header["session_id"]) is not None:
                raise ApplicationError("session_already_exists")
            self._append_batch([header], [])
            return self._claim_handle(_header(self._connection, header["session_id"]), "write")
        finally:
            if not self._session_writers and not self._has_direct_writer:
                self._release_connection()

    def _open_handle(self, session_id, access):
        identifier(session_id)
        if access not in ("read", "write"):
            raise ApplicationError("invalid_request")
        info = self._existing_binding()
        if info is None:
            raise ApplicationError("session_not_found")
        with self._query_connection(info["project_id"]) as (connection, _):
            header = _header(connection, session_id)
        if access == "write":
            self._acquire()
        return self._claim_handle(header, access)

    def _append_claimed_batch(self, events):
        if not isinstance(events, list):
            raise ApplicationError("invalid_request")
        for event in events:
            if not isinstance(event, dict) or event.get("session_id") not in self._session_writers:
                raise ApplicationError("session_read_only")
        return self._append_batch([], events)

    def _handle(self, operation, payload):
        fields = {"read": {"handle_id", "offset", "length"}, "append": {"handle_id", "events"},
                  "flush": {"handle_id"}, "close": {"handle_id"}}
        if operation not in fields or not isinstance(payload, dict) or payload.keys() - fields[operation]:
            raise ApplicationError("invalid_request")
        handle = self._handles.get(identifier(payload.get("handle_id")))
        if handle is None or handle["state"] != "open":
            raise ApplicationError("session_handle_closed")
        if operation == "read":
            return self._read_handle(handle, payload)
        if operation == "close":
            return self._close_handle(handle)
        if handle["access"] != "write":
            raise ApplicationError("session_read_only")
        if operation == "flush":
            return self._flush()
        events = payload.get("events")
        if not isinstance(events, list) or any(not isinstance(event, dict) or event.get("session_id") != handle["id"] for event in events):
            raise ApplicationError("invalid_request")
        return self._append_batch([], events)

    def _read_handle(self, handle, payload):
        offset = _integer(payload.get("offset", 0))
        length = payload.get("length")
        if length is not None:
            _integer(length)
        with self._query_connection(handle["project_id"]) as (connection, project):
            events = [_event(row) for row in connection.execute(
                "SELECT * FROM events WHERE session_id=? ORDER BY seq LIMIT ? OFFSET ?",
                (handle["id"], -1 if length is None else length, offset))]
            assets = AssetStore(project)
            assets.verify(events)
            for event in events:
                if "_private" in event:
                    event["_private"] = assets.hydrate(event["_private"])
            return {"events": events}

    def _close_handle(self, handle):
        if handle["access"] == "write":
            self._flush()
            self._session_writers.pop(handle["id"], None)
        handle["state"] = "closed"
        if not self._session_writers and not self._has_direct_writer:
            self._release_connection()

    def _acquire(self):
        self._assert_writable()
        info = self._bind()
        if self._connection is not None:
            return info
        descriptor = open_private(self._project / ".writer.lock", os.O_RDWR)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ApplicationError("project_in_use") from None
            locked = os.fstat(descriptor)
            current = private_stat(self._project / ".writer.lock")
            if (locked.st_ino, locked.st_dev) != (current.st_ino, current.st_dev):
                raise ApplicationError("project_in_use")
            connection = _open_database(self._project, is_read_only=False)
            try:
                if _metadata(connection, info["project_id"]) != info:
                    raise ApplicationError("storage_corrupt")
            except BaseException:
                connection.close()
                raise
        except BaseException:
            os.close(descriptor)
            raise
        self._writer = descriptor
        self._connection = connection
        return info

    def _normalize_header(self, value):
        if not isinstance(value, dict) or set(value) - _HEADER_FIELDS:
            raise ApplicationError("invalid_request")
        header = dict(value)
        for field in ("session_id", "root_session_id"):
            identifier(header.get(field))
        if type(header.get("depth")) is not int or header["depth"] not in (0, 1):
            raise ApplicationError("invalid_request")
        if header.get("permission_mode") not in ("read-only", "workspace-write", "danger-full-access"):
            raise ApplicationError("invalid_request")
        for field in _PARENT_FIELDS + _CHILD_FIELDS:
            header.setdefault(field, None)
        if header["depth"] == 0:
            if header["session_id"] != header["root_session_id"] or any(
                    header[field] is not None for field in _PARENT_FIELDS + _CHILD_FIELDS):
                raise ApplicationError("storage_conflict")
        else:
            for field in _PARENT_FIELDS + ("child_turn_id",):
                identifier(header[field])
            if any(not isinstance(header[field], str) for field in ("name", "description", "prompt")):
                raise ApplicationError("invalid_request")
        existing = self._connection.execute("SELECT header FROM sessions WHERE session_id=?",
                                            (header["session_id"],)).fetchone()
        if "created_at" not in header:
            header["created_at"] = (_decode(existing["header"])["created_at"] if existing else
                                    datetime.now(timezone.utc).isoformat())
        if not isinstance(header["created_at"], str):
            raise ApplicationError("invalid_request")
        if existing is not None and _decode(existing["header"]) != header:
            raise ApplicationError("storage_conflict")
        return header, existing is not None

    def _insert_headers(self, values):
        for value in values:
            if not isinstance(value, dict) or type(value.get("depth")) is not int:
                raise ApplicationError("invalid_request")
        for value in sorted(values, key=lambda value: value["depth"]):
            header, is_existing = self._normalize_header(value)
            if is_existing:
                continue
            if header["depth"] == 1:
                parent = _header(self._connection, header["parent_session_id"])
                if parent["depth"] != 0 or parent["root_session_id"] != header["root_session_id"]:
                    raise ApplicationError("storage_conflict")
            self._connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (header["session_id"], header["root_session_id"], header["depth"],
                 header["parent_session_id"], header["parent_turn_id"], header["parent_call_id"],
                 header["run_id"], _encode(header)))
            if header["depth"] == 0:
                ensure_directory(self._project / header["session_id"])
            else:
                root = ensure_directory(self._project / header["root_session_id"])
                ensure_directory(ensure_directory(root / "subagents") / header["session_id"])

    def _normalize_event(self, value):
        if not isinstance(value, dict):
            raise ApplicationError("invalid_request")
        event = dict(value)
        if "event_id" in event:
            _integer(event.pop("event_id"), 1)
        for field in ("session_id", "root_session_id"):
            identifier(event.get(field))
        if not isinstance(event.get("kind"), str) or not event["kind"]:
            raise ApplicationError("invalid_request")
        if "turn_id" not in event:
            raise ApplicationError("invalid_request")
        if event["turn_id"] is not None:
            identifier(event["turn_id"])
        elapsed = event.get("elapsed_ms")
        if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            raise ApplicationError("invalid_request")
        if type(event.get("time")) not in (str, int, float):
            raise ApplicationError("invalid_request")
        private = event.get("_private")
        if private is not None and not isinstance(private, dict):
            raise ApplicationError("invalid_request")
        if event["kind"] == "model_input":
            if not isinstance(private, dict) or not isinstance(private.get("request"), dict):
                raise ApplicationError("invalid_request")
            _validate_options(private.get("options"))
        if "event_key" in event and (not isinstance(event["event_key"], str) or not event["event_key"]):
            raise ApplicationError("invalid_request")
        header = _header(self._connection, event["session_id"])
        if event["root_session_id"] != header["root_session_id"]:
            raise ApplicationError("storage_conflict")
        sequence = event.pop("seq", None)
        if sequence is not None:
            _integer(sequence, 1)
        assets = AssetStore(self._project)
        body = assets.externalize(event)
        assets.verify(body)
        return body, sequence

    def _insert_event(self, value):
        event, sequence = self._normalize_event(value)
        body = _encode(event)
        key = event.get("event_key")
        existing = None if key is None else self._connection.execute(
            "SELECT * FROM events WHERE event_key=?", (key,)).fetchone()
        if existing is not None:
            if existing["body"] != body or sequence not in (None, existing["seq"]):
                raise ApplicationError("storage_conflict")
            return _event(existing)
        tail = self._connection.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id=?",
                                        (event["session_id"],)).fetchone()[0]
        if sequence not in (None, tail + 1):
            raise ApplicationError("storage_conflict")
        sequence = tail + 1
        cursor = self._connection.execute(
            "INSERT INTO events(session_id, root_session_id, seq, event_key, body) VALUES (?, ?, ?, ?, ?)",
            (event["session_id"], event["root_session_id"], sequence, key, body))
        event_id = cursor.lastrowid
        for digest, size_bytes in set(AssetStore(self._project).references(event)):
            self._connection.execute("INSERT INTO asset_refs VALUES (?, ?, ?)", (event_id, digest, size_bytes))
        return {**event, "event_id": event_id, "seq": sequence}

    def _append(self, headers, events):
        self._has_direct_writer = True
        return self._append_batch(headers, events)

    def _append_batch(self, headers, events):
        if not isinstance(headers, list) or not isinstance(events, list):
            raise ApplicationError("invalid_request")
        # 复制 JSON 值，避免排队期间调用方修改同一个对象。
        headers, events = _decode(_encode([headers, events]))
        self._acquire()
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            self._insert_headers(headers)
            result = [self._insert_event(value) for value in events]
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                self._state = "unknown"
                raise ApplicationError("storage_result_unknown") from None
            raise
        try:
            connection.execute("COMMIT")
        except BaseException:
            self._state = "unknown"
            raise ApplicationError("storage_result_unknown") from None
        self._is_dirty = True
        return self._hydrate_private(result)

    def _flush(self):
        self._assert_writable()
        if self._connection is None or not self._is_dirty:
            return
        try:
            for suffix in ("", "-wal"):
                path = self._project / ("state.sqlite3" + suffix)
                if not path.exists():
                    continue
                descriptor = open_private(path, os.O_RDONLY)
                try:
                    sync_file(descriptor)
                finally:
                    os.close(descriptor)
            sync_directory(self._project)
            self._is_dirty = False
        except (OSError, ApplicationError):
            self._state = "unknown"
            raise ApplicationError("storage_result_unknown") from None

    def _hydrate_private(self, events):
        assets = AssetStore(self._project)
        assets.verify(events)
        for event in events:
            if "_private" in event:
                event["_private"] = assets.hydrate(event["_private"])
        return events

    def _load_tree(self, root_session_id):
        identifier(root_session_id)
        self._acquire()
        tree = _tree(self._connection, root_session_id)
        tree["events"] = self._hydrate_private(tree["events"])
        return tree

    @contextmanager
    def _query_connection(self, project_id):
        if self._connection is None or self._info["project_id"] != project_id:
            with _read_project(self.home, project_id) as result:
                yield result
            return
        _check_database_files(self._project)
        self._connection.execute("BEGIN")
        try:
            _metadata(self._connection, project_id)
            yield self._connection, self._project
        finally:
            if self._connection.in_transaction:
                self._connection.execute("ROLLBACK")

    def _query(self, operation, payload):
        if not isinstance(operation, str) or operation not in _QUERY_FIELDS or not isinstance(payload, dict):
            raise ApplicationError("invalid_request")
        required, optional = _QUERY_FIELDS[operation]
        if not required <= payload.keys() or payload.keys() - required - optional:
            raise ApplicationError("invalid_request")
        project_id = identifier(payload["project_id"])
        with self._query_connection(project_id) as (connection, project):
            if operation == "export_transcript":
                return self._export(connection, project, project_id, payload)
            if operation == "list_sessions":
                sessions = [{**_stored_header(row), "title": _session_title(connection, row["session_id"])}
                            for row in connection.execute("SELECT * FROM sessions ORDER BY session_id")]
                return {"project_id": project_id, "sessions": sessions}
            return self._query_events(connection, project, operation, payload)

    def _export(self, connection, project, project_id, payload):
        self._assert_writable()
        try:
            return export_transcript(connection, project, project_id,
                                     identifier(payload["root_session_id"]),
                                     _integer(payload["max_bytes"], 1))
        except ApplicationError as error:
            if error.code == "storage_result_unknown":
                self._state = "unknown"
            raise

    @staticmethod
    def _query_events(connection, project, operation, payload):
        assets = AssetStore(project)
        if operation == "read_session":
            session_id = identifier(payload["session_id"])
            header = _header(connection, session_id)
            events = [_event(row) for row in connection.execute(
                "SELECT * FROM events WHERE session_id=? ORDER BY seq", (session_id,))]
            assets.verify(events)
            return {"header": header, "events": [_public_event(event) for event in events]}
        limit = _integer(payload.get("limit", 100), 1)
        if operation == "read_events":
            selected_id = identifier(payload["session_id"])
            _header(connection, selected_id)
            column, cursor_key = "seq", "after_seq"
            selection = "session_id"
        else:
            selected_id = identifier(payload["root_session_id"])
            _root(connection, selected_id)
            column, cursor_key = "event_id", "after_event_id"
            selection = "root_session_id"
        after = _integer(payload.get(cursor_key, 0))
        events = [_event(row) for row in connection.execute(
            f"SELECT * FROM events WHERE {selection}=? AND {column}>? ORDER BY {column} LIMIT ?",
            (selected_id, after, limit))]
        assets.verify(events)
        next_after = events[-1][column] if events else after
        return {"events": [_public_event(event) for event in events], "next_" + cursor_key: next_after}

    def _read_asset(self, project_id, digest):
        with self._query_connection(identifier(project_id)) as (_, project):
            return AssetStore(project).read(digest)

    def _release_connection(self):
        try:
            if self._connection is not None:
                self._connection.close()
        finally:
            self._connection = None
            if self._writer is not None:
                os.close(self._writer)
                self._writer = None

    def _close(self):
        try:
            if self._state != "unknown":
                self._flush()
        finally:
            for handle in self._handles.values():
                handle["state"] = "closed"
            self._session_writers.clear()
            self._release_connection()


def _read_model_request(home, project_id, event_id):
    try:
        with _read_project(home_path(home), identifier(project_id)) as (connection, project):
            row = connection.execute("SELECT * FROM events WHERE event_id=?", (_integer(event_id, 1),)).fetchone()
            if row is None:
                raise ApplicationError("model_request_not_found")
            event = _event(row)
            private = event.get("_private")
            if (event.get("kind") != "model_input" or not isinstance(private, dict)
                    or not isinstance(private.get("request"), dict) or not isinstance(private.get("options"), dict)):
                raise ApplicationError("model_request_not_found")
            return AssetStore(project).hydrate({"request": private["request"], "options": private["options"]})
    except sqlite3.Error as error:
        raise _sqlite_error(error) from None
    except OSError:
        raise ApplicationError("storage_error") from None


async def read_model_request(project_home, project_id, event_id):
    """仅重建已保存的模型入参，不加载 Lua、模型或凭据。"""
    return await asyncio.to_thread(_read_model_request, project_home, project_id, event_id)
