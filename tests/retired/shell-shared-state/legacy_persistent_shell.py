"""真实持久Bash验收：环境、队列、写屏障和进程回收。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path

import pytest
from dsh_lua import ApplicationSpec, RunInput, open_application

_SPEC = spec_from_file_location("shell_jobs_support", Path(__file__).with_name("test_jobs_support.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed_wheel, project, bounded = support.installed_wheel, support.project, support.bounded


@bounded
async def test_ac_jb_014(project):
    home, workspace = project
    (workspace / "child").mkdir()
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        first, outcome = await support.shell(app, model,
            "cd child; export PERSISTENT_VALUE='真实持久环境'; PERSISTENT_LOCAL='未导出变量'; printf '%s' \"$$\"")
        assert outcome["exit_code"] == 0
        pid = outcome["stdout"]
        later, background = await support.shell(app, model,
            "printf '%s|%s|%s|%s' \"$$\" \"$PWD\" \"$PERSISTENT_VALUE\" \"$PERSISTENT_LOCAL\"",
            session_id=first.session_id, background=True)
        assert background["job_id"].startswith("bash-")
        output = await support.job_operation(app, "job_output", later.session_id,
                                            job_id=background["job_id"], wait_ms=8000)
        assert pid in str(output) and "真实持久环境" in str(output)
        assert "未导出变量" in str(output) and str(workspace.resolve() / "child") in str(output)


@bounded
async def test_ac_jb_027(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        first, _ = await support.shell(app, model, "export PERSISTENT_VALUE='仅本主'")
        _, independent = await support.shell(app, model, "printf '%s|%s' \"$PWD\" \"${PERSISTENT_VALUE-unset}\"")
        assert independent["stdout"] == str(workspace.resolve()) + "|unset"
        assert independent["stdout"] != "仅本主"


@bounded
async def test_ac_jb_028(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        _, outcome = await support.shell(app, model, "printf 结果正文; (exit 23)")
        assert outcome["exit_code"] == 23 and outcome["stdout"] == "结果正文"


@bounded
async def test_ac_jb_029(project):
    home, workspace = project
    announced = workspace / "started"
    os.mkfifo(announced)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        async with support.pipe_gate(workspace) as (gate, release):
            reading = asyncio.create_task(support.pipe_message(announced))
            first, running = await support.shell(app, model,
                f"export RESET_ME=old; printf '%s\\n' \"$$\" > {support.quote(announced)}; "
                f"read -r value < {support.quote(gate)}; printf A完成",
                background=True)
            pid = int(await reading)
            _, queued = await support.shell(app, model, "printf B不应执行 > queued.txt",
                                             session_id=first.session_id, background=True, timeout_ms=20)
            await support.job_operation(app, "job_kill", first.session_id, job_id=queued["job_id"])
            assert support.is_alive(pid), "取消排队项不得杀正在执行的命令"
            assert not (workspace / "queued.txt").exists()
            release()
            completed = await support.job_operation(app, "job_output", first.session_id,
                job_id=running["job_id"], wait_ms=8000)
            assert "A完成" in str(completed)
            await app.invoke("wait", {"session_id": first.session_id})


@pytest.mark.parametrize("reset", ("exit", "timeout", "kill"))
@bounded
async def test_ac_jb_015(project, reset):
    home, workspace = project
    announced = workspace / "started"
    os.mkfifo(announced)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        first, _ = await support.shell(app, model, "export RESET_ME=old")
        if reset == "exit":
            _, outcome = await support.shell(app, model, "export RESET_ME=old; exit 9",
                                              session_id=first.session_id)
            assert outcome["exit_code"] == 9
        elif reset == "timeout":
            async with support.pipe_gate(workspace, "timeout-gate") as (gate, _):
                _, returned = await model.run(app, support.call("bash", {
                    "command": f"export RESET_ME=old; read -r value < {support.quote(gate)}",
                    "timeout_ms": 30}), session_id=first.session_id)
                assert returned["bash"] == {"state": "failed", "code": "shell_timeout"}
        else:
            async with support.pipe_gate(workspace, "kill-gate") as (gate, _):
                reading = asyncio.create_task(support.pipe_message(announced))
                _, running = await support.shell(app, model,
                    f"export RESET_ME=old; printf '%s\\n' \"$$\" > {support.quote(announced)}; "
                    f"read -r value < {support.quote(gate)}", session_id=first.session_id, background=True)
                old_pid = int(await reading)
                await support.job_operation(app, "job_kill", first.session_id, job_id=running["job_id"])
                await support.job_operation(app, "job_output", first.session_id,
                                            job_id=running["job_id"], wait_ms=8000)
                assert not support.is_alive(old_pid)
                await app.invoke("wait", {"session_id": first.session_id})
        _, clean = await support.shell(app, model, "printf '%s|%s' \"$PWD\" \"${RESET_ME-unset}\"",
                                         session_id=first.session_id)
        assert clean["stdout"] == str(workspace.resolve()) + "|unset", reset


@bounded
async def test_ac_jb_016(project):
    from time import monotonic

    home, workspace = project
    announced = workspace / "long-started"
    os.mkfifo(announced)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", max_parallel_tool_calls=1, model_transport=model)) as app:
        async with support.pipe_gate(workspace) as (gate, release):
            reading = asyncio.create_task(support.pipe_message(announced))
            handle, running = await support.shell(app, model,
                f"printf '%s\\n' \"$$\" > {support.quote(announced)}; read -r value < {support.quote(gate)}; printf 长命令结束",
                background=True)
            await reading
            began = monotonic()
            _, returned = await model.run(app, support.call("read_file", {"name": "visible.txt"}),
                                          session_id=handle.session_id)
            assert support.successful(returned["read_file"])["text"] == "原始内容"
            released = asyncio.Event()
            def deadline():
                release()
                released.set()
            timer = asyncio.get_running_loop().call_later(max(0, 10.1 - (monotonic() - began)), deadline)
            try:
                await released.wait()
                output = await support.job_operation(app, "job_output", handle.session_id,
                                                     job_id=running["job_id"], wait_ms=8000)
            finally:
                timer.cancel()
            assert monotonic() - began >= 10
            assert "长命令结束" in str(output)
            await app.invoke("wait", {"session_id": handle.session_id})


@bounded
async def test_ac_jb_030(project):
    import sys

    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        handle, _ = await support.shell(app, model, ":")
        script = "import os; os.write(1, b'__DSH_COMMAND_DONE__\\x1e\\x00\\n'); os.write(1, b'x'*300000); os.write(2, b'error-end')"
        _, outcome = await support.shell(app, model,
            f"{support.quote(sys.executable)} -c {support.quote(script)}; printf 最后正文",
            session_id=handle.session_id)
        assert outcome["exit_code"] == 0 and outcome["is_truncated"] is True
        assert len((outcome["stdout"] + outcome["stderr"]).encode()) <= 256 * 1024
        _, after_output = await support.shell(app, model, "printf 协议后继正常", session_id=handle.session_id)
        assert after_output["exit_code"] == 0 and after_output["stdout"] == "协议后继正常"


@bounded
async def test_ac_jb_017(project, monkeypatch):
    from dsh_lua.host.tool_process import ToolProcesses

    home, workspace = project
    entered, release = asyncio.Event(), asyncio.Event()
    actual = ToolProcesses.apply
    reads = []

    async def hold(self, operation, arguments):
        if operation == "read_file":
            reads.append(arguments["name"])
            if len(reads) == 1:
                entered.set()
                await release.wait()
        return await actual(self, operation, arguments)

    monkeypatch.setattr(ToolProcesses, "apply", hold)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", max_parallel_tool_calls=3, model_transport=model)) as app:
        running = asyncio.create_task(model.run(app,
            support.call("read_file", {"name": "visible.txt"}, "before"),
            support.call("bash", {"command": "printf 新内容 > visible.txt"}, "write"),
            support.call("read_file", {"name": "visible.txt"}, "after")))
        try:
            await support.reached(entered)
            assert (workspace / "visible.txt").read_text() == "原始内容"
            release.set()
            handle, returned = await running
            assert support.successful(returned["before"])["text"] == "原始内容"
            assert support.successful(returned["write"])["exit_code"] == 0
            assert support.successful(returned["after"])["text"] == "新内容"
            facts = await support.events(app, handle.session_id)
            calls = support.selected(facts, "tool_result")
            assert [entry["call_id"] for entry in calls] == ["before", "write", "after"]
        finally:
            release.set()
            await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize("action", ("job_kill", "dispose_session", "aclose"))
@bounded
async def test_ac_jb_018(project, action):
    home, workspace = project
    announced = workspace / "processes"
    os.mkfifo(announced)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        async with support.pipe_gate(workspace) as (gate, _):
            reading = asyncio.create_task(support.pipe_message(announced))
            command = (f"bash -c 'read -r value < {support.quote(gate)}' & child=$!; "
                       f"printf '%s %s\\n' \"$$\" \"$child\" > {support.quote(announced)}; wait \"$child\"")
            handle, running = await support.shell(app, model, command, background=True)
            pids = [int(value) for value in (await reading).split()]
            assert all(support.is_alive(pid) for pid in pids)
            if action == "job_kill":
                await support.job_operation(app, action, handle.session_id, job_id=running["job_id"])
                await support.job_operation(app, "job_output", handle.session_id,
                                            job_id=running["job_id"], wait_ms=8000)
            elif action == "dispose_session":
                await app.invoke(action, {"session_id": handle.session_id})
            else:
                await app.aclose()
            assert all(not support.is_alive(pid) for pid in pids), (action, pids)


@bounded
async def test_ac_jb_031(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        _, outcome = await support.shell(app, model, "printf '%s' \"$$\"")
        idle_pid = int(outcome["stdout"])
        assert support.is_alive(idle_pid)
        await app.aclose()
        assert not support.is_alive(idle_pid), "空闲Shell也必须回收"


@bounded
async def test_ac_jb_032(project):
    home, workspace = project
    announced = workspace / "foreground-started"
    os.mkfifo(announced)
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        async with support.pipe_gate(workspace, "foreground-gate") as (gate, release):
            command = (f"export DIRTY=yes; printf '%s\\n' \"$$\" > {support.quote(announced)}; "
                       f"read -r value < {support.quote(gate)}; printf forbidden > after-cancel.txt")
            model.commands["取消正在执行的前台命令"] = support.batch(support.call("bash", {"command": command}))
            reading = asyncio.create_task(support.pipe_message(announced))
            handle = await app.start_turn(RunInput("取消正在执行的前台命令"))
            pid = int(await reading)
            assert await app.cancel_turn(handle.session_id, handle.turn_id)
            try:
                outcome = await asyncio.wait_for(handle.result(), 2)
                assert outcome["state"] == "cancelled"
                assert not support.is_alive(pid)
                assert not (workspace / "after-cancel.txt").exists()
            finally:
                release()
            _, clean = await support.shell(app, model, "printf '%s' \"${DIRTY-clean}\"", session_id=handle.session_id)
            assert clean["stdout"] == "clean"
