"""仅验证宿主存储原语，不在测试中代写业务恢复。"""

import asyncio
import base64
from copy import deepcopy
import hashlib
import sqlite3
import threading
import time
from functools import wraps

import pytest


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 15))
    return run


@pytest.fixture
def storage(tmp_path):
    from dsh_lua.host.project_store import ProjectStore
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return ProjectStore, tmp_path / "home", workspace


def root_header(session="root"):
    return {"session_id": session, "root_session_id": session, "depth": 0,
            "parent_session_id": None, "parent_turn_id": None,
            "parent_call_id": None, "run_id": None, "permission_mode": "read-only"}


def child_header(session="child", root="root", call="delegate"):
    return {"session_id": session, "root_session_id": root, "depth": 1,
            "parent_session_id": root, "parent_turn_id": "parent-turn",
            "parent_call_id": call, "run_id": "run-" + session,
            "child_turn_id": "turn-" + session, "name": session,
            "description": "独立提取", "prompt": "只分析分配内容", "permission_mode": "read-only"}


def event(session="root", *, root="root", kind="user", **fields):
    return {"kind": kind, "session_id": session, "root_session_id": root,
            "turn_id": "turn-" + session, "time": "2026-11-30T00:00:00Z",
            "elapsed_ms": 0, **fields}


def image(data=b"ordered-image"):
    return {"data": base64.b64encode(data).decode(), "sha256": hashlib.sha256(data).hexdigest(),
            "media_type": "image/png", "size_bytes": len(data)}


async def read_all(store, project_id, root="root"):
    result = await store.query("read_tree_events", {"project_id": project_id,
        "root_session_id": root, "after_event_id": 0, "limit": 1000})
    return result["events"]


@bounded
async def test_flush_only_syncs_newly_committed_prefix(storage, monkeypatch):
    import dsh_lua.host.project_store as module

    Store, home, workspace = storage
    store = Store(home, workspace)
    calls, sync = [], module.sync_file
    try:
        await store.append([root_header()], [event(text="首次提交")])
        def record(descriptor):
            calls.append(descriptor)
            return sync(descriptor)
        monkeypatch.setattr(module, "sync_file", record)
        await store.flush()
        first = len(calls)
        assert first > 0
        await store.flush()
        await store.flush()
        assert len(calls) == first
        await store.append([], [event(text="新增提交")])
        await store.flush()
        assert len(calls) > first
        after = len(calls)
        await store.flush()
        assert len(calls) == after
    finally:
        await store.close()


@bounded
async def test_failed_flush_never_marks_prefix_durable(storage, monkeypatch):
    from dsh_lua import ApplicationError
    import dsh_lua.host.project_store as module

    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        await store.append([root_header()], [event(text="待确认提交")])
        def fail_sync(descriptor):
            raise OSError("耐久屏障失败")
        monkeypatch.setattr(module, "sync_file", fail_sync)
        with pytest.raises(ApplicationError, match="storage_result_unknown"):
            await store.flush()
        assert store._is_dirty
        with pytest.raises(ApplicationError, match="storage_result_unknown"):
            await store.flush()
    finally:
        await store.close()


def test_workspace_directory_uses_the_path_slug():
    from dsh_lua.host.project_store import workspace_project_id
    assert workspace_project_id("/Users/bole/Lotsa/DiamondSpins") == "Users-bole-Lotsa-DiamondSpins"
    assert workspace_project_id(None) == "unbound"


@bounded
async def test_ac_ps_030(storage):
    from dsh_lua.host.project_store import workspace_project_id
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.acquire()
        assert info["project_id"] == workspace_project_id(str(workspace.resolve()))
        await store.append([root_header(), child_header()],
                            [event(text="根"), event("child", text="子")])
        project = home / "projects" / info["project_id"]
        assert (project / "state.sqlite3").is_file()
        assert (project / "root" / "subagents" / "child").is_dir()
        assert not (project / "child").exists()
        assert not (project / "root" / "state.sqlite3").exists()
    finally:
        await store.close()


@bounded
async def test_ac_ps_031(storage, tmp_path):
    Store, home, workspace = storage
    first = Store(home, workspace)
    info = await first.info()
    await first.close()
    db_path = home / "projects" / info["project_id"] / "state.sqlite3"
    held = sqlite3.connect(db_path, isolation_level=None, timeout=0, check_same_thread=False)
    held.execute("BEGIN EXCLUSIVE")

    def release():
        time.sleep(0.3)
        held.execute("ROLLBACK")
        held.close()

    threading.Thread(target=release, daemon=True).start()
    other_workspace = tmp_path / "other"
    other_workspace.mkdir()
    second = Store(home, other_workspace)
    try:
        other = await second.info()
        assert other["project_id"] != info["project_id"]
        assert other["workspace_path"] == str(other_workspace.resolve())
    finally:
        await second.close()


@bounded
async def test_ac_ps_032(storage):
    from dsh_lua.host.project_store import workspace_project_id
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.acquire()
        await store.append([root_header(), child_header()], [
            event(kind="accepted", text="不是标题"),
            event(kind="input", text=" \n "),
            event(kind="input", text="  第一句\n标题  " + "甲" * 100),
            event(kind="input", text="后一句"),
            event("child", kind="input", text="子任务标题"),
        ])
        listed = await store.query("list_sessions", {"project_id": info["project_id"]})
        by_id = {item["session_id"]: item for item in listed["sessions"]}
        assert listed["project_id"] == workspace_project_id(str(workspace.resolve()))
        assert (home / "projects" / listed["project_id"]).is_dir()
        assert by_id["root"]["session_id"] == "root"
        assert by_id["root"]["title"] == ("第一句 标题 " + "甲" * 100)[:80]
        assert "后一句" not in by_id["root"]["title"]
        assert by_id["child"]["title"] == "子任务标题"
    finally:
        await store.close()


@bounded
async def test_constructor_and_history_do_not_create_unknown_project(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    assert not home.exists()
    try:
        with pytest.raises(ApplicationError):
            await store.query("list_sessions", {"project_id": "missing-project"})
        assert not home.exists()
    finally:
        await store.close()
        await store.close()


@bounded
async def test_binding_canonicalizes_alias_and_keeps_empty_binding_distinct(storage):
    Store, home, workspace = storage
    alias = workspace.parent / "alias"
    alias.symlink_to(workspace, target_is_directory=True)
    stores = [Store(home, path) for path in (workspace, alias, None, None)]
    try:
        infos = [await store.info() for store in stores]
        assert infos[0] == infos[1]
        assert infos[0]["workspace_path"] == str(workspace.resolve())
        assert infos[2] == infos[3]
        assert infos[2]["workspace_path"] is None
        from dsh_lua.host.project_store import workspace_project_id
        assert infos[0]["project_id"] == workspace_project_id(str(workspace.resolve()))
        assert infos[2]["project_id"] == "unbound"
    finally:
        for store in stores:
            await store.close()


@bounded
async def test_writer_lock_is_stable_reentrant_and_released_on_close(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    first, second = Store(home, workspace), Store(home, workspace)
    try:
        info = await first.acquire()
        assert await first.acquire() == info
        lock = home / "projects" / info["project_id"] / ".writer.lock"
        inode = lock.stat().st_ino
        with pytest.raises(ApplicationError) as raised:
            await second.acquire()
        assert raised.value.code == "project_in_use"
        await first.close()
        assert lock.stat().st_ino == inode
        assert await second.acquire() == info
        assert lock.stat().st_ino == inode
    finally:
        await first.close()
        await second.close()


@bounded
async def test_append_allocates_project_ids_and_contiguous_session_sequences(storage):
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.acquire()
        first = await store.append([root_header(), child_header()],
            [event(text="根"), event("child", text="子"), event(text="再次根")])
        assert [item["seq"] for item in first] == [1, 1, 2]
        ids = [item["event_id"] for item in first]
        assert ids == sorted(set(ids))
        second = await store.append([], [event("child", text="再次子")])
        assert second[0]["seq"] == 2 and second[0]["event_id"] > ids[-1]
        assert len(await read_all(store, info["project_id"])) == 4
        assert (home / "projects" / info["project_id"] / "root" / "subagents" / "child").is_dir()
    finally:
        await store.close()


@bounded
async def test_append_rolls_back_header_and_events_on_wrong_sequence(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.info()
        with pytest.raises(ApplicationError):
            await store.append([root_header()], [event(text="不可部分提交"), event(seq=99)])
        sessions = await store.query("list_sessions", {"project_id": info["project_id"]})
        assert sessions["sessions"] == []
    finally:
        await store.close()


@bounded
async def test_append_rejects_foreign_roots_and_duplicate_parent_source(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        await store.append([root_header(), child_header()], [event()])
        for headers, events in [([], [event("child", root="other")]),
                                ([child_header("forged")], []),
                                ([child_header("orphan", root="absent", call="other")], [])]:
            with pytest.raises(ApplicationError):
                await store.append(headers, events)
        assert [item["session_id"] for item in (await store.load_tree("root"))["headers"]] == ["root", "child"]
    finally:
        await store.close()


@bounded
async def test_event_key_retries_are_idempotent_but_conflicting_body_is_rejected(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    original = event(event_key="unique-source", text="事实")
    try:
        first = await store.append([root_header()], [original])
        assert await store.append([root_header()], [deepcopy(original)]) == first
        with pytest.raises(ApplicationError) as raised:
            await store.append([], [{**original, "text": "篡改"}])
        assert raised.value.code == "storage_conflict"
        assert (await store.load_tree("root"))["events"] == first
    finally:
        await store.close()


@bounded
async def test_public_projection_removes_private_without_mutating_request(storage):
    Store, home, workspace = storage
    store = Store(home, workspace)
    private = {"request": {"messages": [{"role": "user", "text": "原始输入"}]}, "options": {"model": "saved"}}
    try:
        info = await store.info()
        await store.append([root_header()], [event(kind="model_input", event_key="internal-request-source", _private=private)])
        public = await read_all(store, info["project_id"])
        assert len(public) == 1 and not {"_private", "event_key"}.intersection(public[0])
        stored = (await store.load_tree("root"))["events"][0]
        assert stored["_private"] == private and stored["event_key"] == "internal-request-source"
    finally:
        await store.close()


@bounded
async def test_readonly_queries_reject_unknown_parameters_and_home_escape(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.info()
        for payload in ({"project_id": info["project_id"], "unexpected": True},
                        {"project_id": "../outside"}, {"project_id": "/tmp/outside"}):
            with pytest.raises(ApplicationError):
                await store.query("list_sessions", payload)
    finally:
        await store.close()


@bounded
async def test_request_credentials_are_rejected_before_storage(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        info = await store.info()
        private = {"request": {"messages": []}, "options": {"model": "safe", "api_key": "never-write-this-token"}}
        with pytest.raises(ApplicationError):
            await store.append([root_header()], [event(kind="model_input", _private=private)])
        assert (await store.query("list_sessions", {"project_id": info["project_id"]}))["sessions"] == []
        for path in (home / "projects" / info["project_id"]).glob("state.sqlite3*"):
            assert b"never-write-this-token" not in path.read_bytes()
    finally:
        await store.close()


@bounded
async def test_load_tree_refuses_child_resume(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    try:
        await store.append([root_header(), child_header()], [event("child")])
        with pytest.raises(ApplicationError) as raised:
            await store.load_tree("child")
        assert raised.value.code == "subagent_not_resumable"
    finally:
        await store.close()


@bounded
async def test_assets_preserve_duplicate_positions_and_validate_each_read(storage):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    store = Store(home, workspace)
    pictures = [image(b"first"), image(b"second"), image(b"first")]
    try:
        info = await store.info()
        await store.append([root_header()], [event(kind="model_input", _private={"request": {"images": pictures}, "options": {}})])
        restored = (await store.load_tree("root"))["events"][0]["_private"]["request"]["images"]
        assert restored == pictures
        digest = pictures[0]["sha256"]
        target = home / "projects" / info["project_id"] / "assets" / "sha256" / digest[:2] / digest
        assert target.read_bytes() == b"first"
        assert await store.read_asset(info["project_id"], digest) == b"first"
        target.write_bytes(b"wrong")
        with pytest.raises(ApplicationError) as raised:
            await store.read_asset(info["project_id"], digest)
        assert raised.value.code == "asset_integrity_error"
        with pytest.raises(ApplicationError) as raised:
            await store.load_tree("root")
        assert raised.value.code == "asset_integrity_error"
    finally:
        await store.close()


@bounded
async def test_storage_transactions_do_not_block_event_loop(storage, monkeypatch):
    Store, home, workspace = storage
    entered, release = threading.Event(), threading.Event()
    original = sqlite3.connect

    class HeldCursor(sqlite3.Cursor):
        def execute(self, sql, parameters=()):
            if sql.lstrip().upper().startswith("INSERT") and "events" in sql.lower():
                entered.set()
                assert release.wait(4), "受管线程未获释放"
            return super().execute(sql, parameters)

        def executemany(self, sql, parameters):
            for row in parameters:
                self.execute(sql, row)
            return self

    class HeldConnection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            kwargs["factory"] = HeldCursor
            return super().cursor(*args, **kwargs)

        def execute(self, sql, parameters=()):
            return self.cursor().execute(sql, parameters)

        def executemany(self, sql, parameters):
            return self.cursor().executemany(sql, parameters)

    def connect(*args, **kwargs):
        kwargs["factory"] = HeldConnection
        return original(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    store = Store(home, workspace)
    task = asyncio.create_task(store.append([root_header()], [event()]))
    try:
        for _ in range(200):
            if entered.is_set():
                break
            await asyncio.sleep(0.005)
        assert entered.is_set(), "事务没有到达实际SQLite写入"
        marker = []
        asyncio.get_running_loop().call_soon(marker.append, "事件循环仍运行")
        await asyncio.sleep(0.01)
        assert marker == ["事件循环仍运行"]
    finally:
        release.set()
        await task
        await store.close()


@bounded
async def test_database_uses_required_durability_and_refuses_future_version(storage, monkeypatch):
    from dsh_lua import ApplicationError
    Store, home, workspace = storage
    original = sqlite3.connect
    configured = {}

    class ObservedConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            cursor = super().execute(sql, *args, **kwargs)
            if sql.upper().startswith("PRAGMA ") and "=" in sql:
                name = sql.split()[1].split("=")[0].lower()
                if name in {"foreign_keys", "synchronous", "fullfsync", "checkpoint_fullfsync"}:
                    configured[name] = super().execute("PRAGMA " + name).fetchone()[0]
            return cursor

    def connect(*args, **kwargs):
        kwargs["factory"] = ObservedConnection
        return original(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    store = Store(home, workspace)
    info = await store.acquire()
    await store.append([root_header()], [event()])
    assert configured["foreign_keys"] == 1 and configured["synchronous"] == 2
    assert configured["fullfsync"] == configured["checkpoint_fullfsync"] == 1
    await store.close()
    path = home / "projects" / info["project_id"] / "state.sqlite3"
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA user_version").fetchone()[0] > 0
        connection.execute("PRAGMA user_version=2147483647")
    reopened = Store(home, workspace)
    try:
        with pytest.raises(ApplicationError):
            await reopened.acquire()
    finally:
        await reopened.close()
