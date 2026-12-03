"""后台原生执行域不占前台持久Shell，真实进程与回环HTTP验收。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

import pytest

from dsh_lua import ApplicationSpec, open_application

_SPEC = spec_from_file_location("isolated_shell_support", Path(__file__).with_name("test_jobs_support.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed_wheel, project, bounded = support.installed_wheel, support.project, support.bounded


async def wait_file(path):
    async with asyncio.timeout(8):
        while not path.exists():
            await asyncio.sleep(.01)
    return path.read_text()


@bounded
async def test_ac_jb_045(project):
    home, workspace = project
    ready = workspace / "http-ready"
    script = workspace / "server.py"
    script.write_text("from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler\nfrom pathlib import Path\n"
                      "class Handler(BaseHTTPRequestHandler):\n def do_GET(self):\n  self.send_response(200); self.end_headers(); self.wfile.write(b'background-http-ready')\n"
                      "server=ThreadingHTTPServer(('127.0.0.1',0),Handler)\n"
                      "Path('http-ready').write_text(str(server.server_port))\nserver.serve_forever()\n")
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="danger-full-access", model_transport=model)) as app:
        first, job = await support.shell(app, model, f"{support.quote(sys.executable)} {support.quote(script)}", background=True)
        port = await wait_file(ready)
        try:
            _, outcome = await asyncio.wait_for(support.shell(app, model,
                f"curl --max-time 2 --silent --fail http://127.0.0.1:{port}/", session_id=first.session_id), 5)
            assert outcome["exit_code"] == 0 and outcome["stdout"] == "background-http-ready"
            observed = await support.job_operation(app, "job_observe", first.session_id, job_id=job["job_id"])
            assert observed["status"] == "running"
        finally:
            await support.job_operation(app, "job_kill", first.session_id, job_id=job["job_id"])


@bounded
async def test_ac_jb_046(project):
    home, workspace = project
    (workspace / "child").mkdir()
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="danger-full-access", model_transport=model)) as app:
        first, foreground = await support.shell(app, model, "cd child; export KEPT=$'中文\\n带引号\"'; export -n HOME; LOCAL_ONLY=private; printf '%s' $$")
        _, receipt = await support.shell(app, model, "printf '%s|%s|%s|%s|%s' \"$$\" \"$PWD\" \"$KEPT\" \"${LOCAL_ONLY-unset}\" \"${HOME-unset}\"", session_id=first.session_id, background=True)
        output = await support.job_operation(app, "job_output", first.session_id, job_id=receipt["job_id"], wait_ms=8000)
        text = output["stdout"]["text"]
        assert text.split("|", 1)[0] != foreground["stdout"]
        assert str(workspace.resolve() / "child") in text and '中文\n带引号"' in text and text.endswith("|unset|unset")


@bounded
async def test_ac_jb_047(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="danger-full-access", model_transport=model)) as app:
        first, before = await support.shell(app, model, "export KEPT=parent; printf '%s' $$")
        _, receipt = await support.shell(app, model, "cd /; export KEPT=child; printf child-done", session_id=first.session_id, background=True)
        done = await support.job_operation(app, "job_output", first.session_id, job_id=receipt["job_id"], wait_ms=8000)
        assert "child-done" in str(done)
        await app.invoke("wait", {"session_id": first.session_id})
        _, after = await support.shell(app, model, "printf '%s|%s|%s' \"$$\" \"$PWD\" \"$KEPT\"", session_id=first.session_id)
        assert after["stdout"] == before["stdout"] + "|" + str(workspace.resolve()) + "|parent"


@pytest.mark.parametrize("stop", ["kill", "timeout"])
@bounded
async def test_ac_jb_048(project, stop):
    home, workspace = project
    ready = workspace / "started"
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="danger-full-access", model_transport=model)) as app:
        first, before = await support.shell(app, model, "export KEPT=parent; printf '%s' $$")
        _, receipt = await support.shell(app, model, f"printf '%s' $$ > {support.quote(ready)}; sleep 30",
                                         session_id=first.session_id, background=True, timeout_ms=200 if stop == "timeout" else None)
        pid = int(await wait_file(ready))
        if stop == "kill":
            await support.job_operation(app, "job_kill", first.session_id, job_id=receipt["job_id"])
        result = await support.job_operation(app, "job_output", first.session_id, job_id=receipt["job_id"], wait_ms=8000)
        assert result["status"] in {"killed", "failed"}
        assert not support.is_alive(pid)
        await app.invoke("wait", {"session_id": first.session_id})
        _, after = await support.shell(app, model, "printf '%s|%s' \"$$\" \"$KEPT\"", session_id=first.session_id)
        assert after["stdout"] == before["stdout"] + "|parent"


@bounded
async def test_ac_jb_049(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="danger-full-access", model_transport=model)) as app:
        first, one = await support.shell(app, model, "printf '%s' $$ > one; sleep 30", background=True)
        await wait_file(workspace / "one")
        _, two = await support.shell(app, model, "printf '%s' $$ > two; sleep 30", session_id=first.session_id, background=True)
        pid = int(await wait_file(workspace / "two"))
        await support.job_operation(app, "job_kill", first.session_id, job_id=one["job_id"])
        assert support.is_alive(pid)
        assert (await support.job_operation(app, "job_observe", first.session_id, job_id=two["job_id"]))["status"] == "running"
        await support.job_operation(app, "job_kill", first.session_id, job_id=two["job_id"])


@bounded
async def test_ac_jb_050(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, permission_mode="read-only", model_transport=model)) as app:
        first, receipt = await support.shell(app, model, "printf forbidden > forbidden.txt", background=True)
        result = await support.job_operation(app, "job_output", first.session_id, job_id=receipt["job_id"], wait_ms=8000)
        assert result["result"]["exit_code"] != 0
        assert not (workspace / "forbidden.txt").exists()
