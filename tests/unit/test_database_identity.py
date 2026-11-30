"""连接实际打开的文件必须仍是打开前钉住的对象，路径换回不能放行。"""

import asyncio
from functools import wraps
from pathlib import Path
import shutil
import sqlite3

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 20))
    return run


@bounded
async def test_changed_database_object_is_rejected_before_any_new_write(tmp_path, monkeypatch):
    home = tmp_path / "home"

    async def model(_):
        yield "正常正文"

    settings = ApplicationSpec(project_home=home, model_transport=model)
    async with open_application(settings) as app:
        run = await app.start_turn(RunInput("首次已提交"))
        await run.result()
        info = await app.invoke("project_info", {})
    database = home / "projects" / info["project_id"] / "state.sqlite3"
    other = tmp_path / "other-private.sqlite3"
    shutil.copy2(database, other)
    connect = sqlite3.connect

    def original_rows():
        with connect(other) as reader:
            return reader.execute("SELECT * FROM sessions ORDER BY session_id").fetchall(), reader.execute("SELECT * FROM events ORDER BY event_id").fetchall()

    before = original_rows()
    changed = []

    def replace_before_open(path, *args, **kwargs):
        if str(database) in str(path) and "mode=rw" in str(path) and not changed:
            original = database.with_name("original.sqlite3")
            database.rename(original)
            other.rename(database)
            try:
                opened = connect(path, *args, **kwargs)
            finally:
                database.rename(other)
                original.rename(database)
            changed.append(True)
            return opened
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", replace_before_open)
    with pytest.raises((ApplicationError, ExceptionGroup)):
        async with open_application(settings) as app:
            run = await app.start_turn(RunInput("变化对象不得接收写入"))
            await run.result()
    assert changed and original_rows() == before
