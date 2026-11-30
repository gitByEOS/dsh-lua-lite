"""持久化资源和信任边界的精确回归。"""

import asyncio
from functools import wraps
import os
from pathlib import Path
import threading

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.host.project_store import ProjectStore


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 15))
    return run


def test_invalid_project_home_is_structured():
    for home in ("", "\x00", 42, object()):
        with pytest.raises(ApplicationError, match="invalid_project_home"):
            ProjectStore(home, None)


@bounded
async def test_replaced_lock_inode_cannot_grant_write_ownership(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "home", None)
    info = await store.info()
    lock = tmp_path / "home" / "projects" / info["project_id"] / ".writer.lock"
    original = os.fstat
    changed = False

    def swap(descriptor):
        nonlocal changed
        value = original(descriptor)
        if not changed and value.st_ino == lock.stat().st_ino:
            changed = True
            lock.rename(lock.with_name("old.lock"))
            lock.touch(mode=0o600)
        return value

    monkeypatch.setattr(os, "fstat", swap)
    try:
        with pytest.raises(ApplicationError, match="project_in_use"):
            await store.acquire()
        assert changed
    finally:
        await store.close()


@bounded
async def test_cancelled_storage_waiter_waits_for_real_thread_completion(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "home", None)
    entered, release = threading.Event(), threading.Event()
    original = store._bind

    def block():
        entered.set()
        assert release.wait(5)
        return original()

    monkeypatch.setattr(store, "_bind", block)
    task = asyncio.create_task(store.info())
    await asyncio.to_thread(entered.wait, 5)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await store.close()


@bounded
async def test_storage_follow_waiter_does_not_pin_application_close(tmp_path):
    async def model(_):
        yield "已结束"
    app = None
    async with open_application(ApplicationSpec(project_home=tmp_path / "home", model_transport=model)) as app:
        run = await app.start_turn(RunInput("追读关闭"))
        await run.result()
        project = (await app.invoke("project_info", {}))["project_id"]
        page = await app.invoke("read_events", {"project_id": project, "session_id": run.session_id,
            "after_seq": 0, "limit": 1000})
        follow = asyncio.create_task(app.invoke("follow_events", {"session_id": run.session_id,
            "after_seq": page["next_after_seq"], "limit": 1000}))
        await app.aclose()
        try:
            await follow
        except ApplicationError as error:
            assert error.code in ("application_closed", "host_operation_failed")
