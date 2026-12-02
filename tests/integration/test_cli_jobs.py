"""真实发布CLI不等待活任务，退出必须回收命令资源。"""

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path

import pytest

_SPEC = spec_from_file_location("cli_jobs_support", Path(__file__).with_name("test_jobs_support.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed_wheel, project, bounded = support.installed_wheel, support.project, support.bounded


@pytest.mark.parametrize("format", ("text", "jsonl"))
@bounded
async def test_ac_jb_019(project, format):
    await cli_background_case(project, format, "release")


@pytest.mark.parametrize("format", ("text", "jsonl"))
@bounded
async def test_ac_jb_043(project, format):
    await cli_background_case(project, format, "result")


async def cli_background_case(project, format, observation):
    home, workspace = project
    announced = workspace / "announced"
    os.mkfifo(announced)
    pid = None
    process = None
    async with support.pipe_gate(workspace) as (gate, _):
        command = f"printf '%s\\n' \"$$\" > {support.quote(announced)}; read -r value < {support.quote(gate)}"
        announced_task = asyncio.create_task(support.pipe_message(announced))

        async def respond(request, writer):
            outputs = [entry for entry in request["input"] if entry.get("type") == "function_call_output"]
            if not outputs:
                await support.send_response(writer, calls=[support.call("bash", {"command": command, "background": True})])
            else:
                outcome = json.loads(outputs[-1]["output"])
                assert outcome["state"] == "succeeded", outcome
                assert outcome["value"]["job_id"].startswith("bash-")
                await asyncio.shield(announced_task)
                await support.send_response(writer, text="后台任务已经登记")

        async with support.gateway(respond) as (endpoint, requests):
            process = await support.cli(workspace, home, endpoint, format=format,
                extra=("--permission-mode", "danger-full-access"))
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), 20)
                assert process.returncode == 0, stderr.decode()
                pid = int(await announced_task)
                if observation == "release":
                    assert not support.is_alive(pid), "CLI退出后后台Shell仍存在"
                    assert len(requests) == 2, "关闭不得继续唤醒模型"
                    return
                if format == "jsonl":
                    frames = [json.loads(line) for line in stdout.splitlines()]
                    final = [frame for frame in frames if frame["kind"] == "result"]
                    assert len(final) == 1 and frames[-1] == final[0]
                    assert final[0]["text"] == "后台任务已经登记"
                else:
                    assert stdout.decode().count("后台任务已经登记") == 1
            finally:
                announced_task.cancel()
                await asyncio.gather(announced_task, return_exceptions=True)
                if process.returncode is None:
                    process.kill()
                    await process.communicate()
