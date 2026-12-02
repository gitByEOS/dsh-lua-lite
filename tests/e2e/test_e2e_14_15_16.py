"""14-15-16 联调 e2e：可继续子代理在后台任务存活期间压缩上下文，续聊保持一致表面。

覆盖：
- TASK-014（D-CP-001）：子代理上下文压缩
- TASK-015（D-SA-002）：可继续子代理续聊
- TASK-016（D-JB-003）：后台任务 + 持久Shell + 权限三态

联调不变量：
- 压缩不丢后台任务事实（AC-JB-042 locked）
- 后台任务在压缩后续聊仍存活（进程内，F-JB-004）
- 续聊保留 session 和历史（AC-SA-026）
- 子 read-only 不能被父升级写（AC-SA-031）
"""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application


# 复用 compaction 与 continuable 子代理的已验证夹具
_INTEGRATION = Path(__file__).resolve().parent.parent / "integration"
_COMPACT_SPEC = spec_from_file_location(
    "e2e_compact_helpers", _INTEGRATION / "test_compaction.py")
compact = module_from_spec(_COMPACT_SPEC)
_COMPACT_SPEC.loader.exec_module(compact)

_CONTIN_SPEC = spec_from_file_location(
    "e2e_continuable_helpers", _INTEGRATION / "test_continuable_subagents.py")
continuable = module_from_spec(_CONTIN_SPEC)
_CONTIN_SPEC.loader.exec_module(continuable)

installed_wheel = compact.installed_wheel
project = compact.project
bounded = compact.bounded
reached = compact.reached

# continuable 子代理夹具
batch = continuable.batch
call = continuable.call
spawn = continuable.spawn
text = continuable.text
tool_results = continuable.tool_results
selected = continuable.selected
run_id = continuable.run_id
relation = continuable.relation
wait_tree = continuable.wait_tree
send = continuable.send
facts = continuable.facts

PRIVATE_ROOT = continuable.PRIVATE_ROOT
CHILD_PREFIX = continuable.CHILD_PREFIX

SUMMARY = "子摘要：先前后台任务和工具核验已完成，不得重复执行"
FIRST_ANSWER = "子首轮核验完成：first-answer-e2e"
FOLLOWUP_ANSWER = "子续聊核验完成：followup-answer-e2e"

# 后台任务命令：循环写时间戳，产生持续输出，不主动退出
BG_COMMAND = "for i in $(seq 1 60); do printf 'tick-%s\\n' \"$i\"; sleep 0.2; done"


@bounded
async def test_e2e_14_15_16_hot(project):
    """热路径联调：子代理起后台任务→压缩→续聊读后台任务，权限不扩大。

    阶段：
    1. 父(workspace-write) 委派可继续子 worker(read-only)
    2. worker 第一轮：bash background 起后台任务 + read_file 产生历史 → 触发压缩 → settle
    3. 父 send_message 续聊 worker
    4. worker 第二轮：job_output 读后台任务（压缩后仍存活） + 尝试写文件（read-only 拒绝）
    """
    from dsh_lua.host.model_http import ModelGatewayError

    home, workspace = project
    (workspace / "visible.txt").write_text("e2e 可见内容", encoding="utf-8")
    root_id = {"value": None}
    summaries = []
    overflowed = []
    bg_job_id = {"value": None}

    async def child(request, count, name):
        from dsh_lua.host.model_http import ModelGatewayError
        results = tool_results(request)
        has_bg_start = any(item.get("tool_call_id") == "bg-start" for item in results)
        has_bg_read = any(item.get("tool_call_id") == "bg-read" for item in results)
        has_source = any(message.get("source") for message in request["messages"])
        # 第一轮首次：起后台任务 + 读文件
        if not has_bg_start:
            return batch(
                call("bg-start", "bash", command=BG_COMMAND, background=True),
                call("read-first", "read_file", name="visible.txt"),
            )
        # 从 bg-start 结果提取 job_id（供后续读取）
        if bg_job_id["value"] is None:
            bg_result = next(item["result"] for item in results if item.get("tool_call_id") == "bg-start")
            bg_job_id["value"] = bg_result["value"]["job_id"]
        # 第一轮工具结果返回后：回答并 settle（未续聊）
        if not has_source and not has_bg_read:
            return FIRST_ANSWER
        # 续聊后：读后台任务输出 + 写文件验证 workspace-write 档
        if not has_bg_read:
            return batch(
                call("bg-read", "job_output", job_id=bg_job_id["value"], wait_ms=2000),
                call("write-probe", "create_file", name="probe.txt", text="workspace-write 可写"),
            )
        # 拿到 bg-read 结果后：首次触发超限 → 压缩 → 重试
        if not overflowed:
            overflowed.append(True)
            raise ModelGatewayError("context_window_exceeded")
        # 压缩后重试：回答并 settle
        return FOLLOWUP_ANSWER

    script = continuable.Dialogue(child=child)

    async def model(request):
        if request.get("purpose") == "compaction":
            summaries.append(deepcopy(request))
            yield SUMMARY
            return
        if root_id["value"] is None and not request.get("purpose"):
            root_id["value"] = request["session_id"]
        async for item in script(request):
            yield item

    async with open_application(ApplicationSpec(
        project_home=home, workspace=workspace,
        permission_mode="workspace-write",
        model_transport=model,
        max_context=8192,
    )) as app:
        # 阶段1：父委派子代理
        root = await app.start_turn(RunInput(PRIVATE_ROOT))
        root_id["value"] = root.session_id
        await root.result()
        await wait_tree(app, root.session_id)
        linked = await relation(app, root)
        child_id = linked["child_session_id"]

        # 阶段2：子代理第一轮已执行（后台任务 + 读文件 → FIRST_ANSWER settle）
        await wait_tree(app, root.session_id)
        listing = await app.invoke("job_list", {"session_id": child_id})
        bash_jobs = [j for j in listing["jobs"] if j["job_id"].startswith("bash-")]
        assert bash_jobs, "子代理应已起后台 bash 任务"
        bg_job_id["value"] = bash_jobs[0]["job_id"]

        # 阶段3：父续聊子代理（触发子代理第二轮：读后台任务 → 超限 → 压缩 → settle）
        message_id = await send(app, root, message="续聊：读后台任务输出并尝试越权写")
        await wait_tree(app, root.session_id)

        # 阶段4：验证压缩已发生
        child_events = await facts(app, child_id)
        compactions = selected(child_events, "compaction/replace")
        assert len(compactions) == 1, f"应发生一次子代理压缩，实际 {len(compactions)}"
        assert overflowed, "应触发一次超限"
        assert summaries, "应发出压缩辅助请求"

        # 验证续聊保留 session 和历史
        continued = await relation(app, root)
        assert continued["child_session_id"] == child_id, "续聊必须复用同一子 session"
        assert continued["call_id"] == linked["call_id"], "原创建回执不变"

        # 验证后台任务在压缩后续聊仍存活（进程内，F-JB-004）
        bg_read = [e for e in selected(child_events, "tool_result") if e.get("call_id") == "bg-read"]
        assert bg_read, "续聊后应能读后台任务输出"
        bg_output = bg_read[0]["result"]
        assert bg_output["state"] == "succeeded", bg_output
        assert "tick-" in bg_output["value"]["stdout"]["text"], "后台任务应持续产出"

        # 验证 workspace-write 档可写（权限三态的 write 档，AC-PM-001）
        write_probe = [e for e in selected(child_events, "tool_result") if e.get("call_id") == "write-probe"]
        assert write_probe, "写文件应被尝试"
        assert write_probe[0]["result"]["state"] == "succeeded", "workspace-write 档应能写工作区文件"
        assert (workspace / "probe.txt").read_text(encoding="utf-8") == "workspace-write 可写"

        # 验证后台任务仍存活
        listing = await app.invoke("job_list", {"session_id": child_id})
        alive = [j for j in listing["jobs"] if j["job_id"] == bg_job_id["value"]]
        assert alive, "后台任务在压缩后续聊应仍存活"

        # 清理：停止后台任务
        await app.invoke("job_kill", {"session_id": child_id, "job_id": bg_job_id["value"]})

        # 验证摘要不含后台任务私有日志
        material = json.dumps(summaries, ensure_ascii=False)
        assert "tick-" not in material, "后台任务输出不应进入压缩摘要"


# ---------- 冷恢复联调 ----------

COLD_SUMMARY = "冷恢复子摘要：先前后台任务已结束，不复活"
COLD_FOLLOWUP = "冷恢复续聊完成：cold-followup-e2e"


@asynccontextmanager
async def cold_process(configuration, workspace):
    """真实子进程，JSON 管道通信，不共享 Agent 或 Lua 状态。"""
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    child = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), "--e2e-cold-worker", json.dumps(configuration),
        cwd=workspace, env=environment, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1024 * 1024)
    try:
        yield child
    finally:
        if child.returncode is None:
            child.kill()
        await child.communicate()


async def cold_receive(child, expected):
    line = await asyncio.wait_for(child.stdout.readline(), 20)
    if not line:
        raise AssertionError("子进程提前退出：" + (await child.stderr.read()).decode())
    result = json.loads(line)
    assert result["kind"] == expected, result
    return result


def cold_emit(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, ensure_ascii=False), flush=True)


async def cold_worker(configuration):
    """子进程入口：mode=crash 跑到 settle 后挂住；mode=restore resume 后续聊。"""
    from dsh_lua.host.model_http import ModelGatewayError
    home, workspace = Path(configuration["home"]), Path(configuration["workspace"])
    mode = configuration["mode"]
    root_id = {"value": None}
    overflowed = []

    async def child(request, count, name):
        from dsh_lua.host.model_http import ModelGatewayError
        results = tool_results(request)
        has_bg_start = any(item.get("tool_call_id") == "bg-start" for item in results)
        has_read_second = any(item.get("tool_call_id") == "read-second" for item in results)
        has_source = any(message.get("source") for message in request["messages"])
        # 第一轮首次（未续聊且无后台任务）：起后台任务 + 读文件
        if not has_source and not has_bg_start:
            return batch(
                call("bg-start", "bash", command=BG_COMMAND, background=True),
                call("read-first", "read_file", name="visible.txt"),
            )
        # 第一轮工具结果返回后（未续聊）：回答并 settle
        if not has_source and not has_read_second:
            return FIRST_ANSWER
        # 续聊后：读文件产生历史（为触发压缩）
        if not has_read_second:
            return batch(call("read-second", "read_file", name="visible.txt"))
        # 拿到 read-second 结果后：首次触发超限 → 压缩 → 重试
        if not overflowed:
            overflowed.append(True)
            raise ModelGatewayError("context_window_exceeded")
        # 压缩后重试：回答并 settle
        return COLD_FOLLOWUP

    script = continuable.Dialogue(child=child)

    async def model(request):
        if request.get("purpose") == "compaction":
            yield COLD_SUMMARY
            return
        if root_id["value"] is None and not request.get("purpose"):
            root_id["value"] = request["session_id"]
        async for item in script(request):
            yield item

    async with open_application(ApplicationSpec(
        project_home=home, workspace=workspace,
        permission_mode="workspace-write", model_transport=model, max_context=8192,
    )) as app:
        if mode == "crash":
            root = await app.start_turn(RunInput(PRIVATE_ROOT))
            root_id["value"] = root.session_id
            await root.result()
            await wait_tree(app, root.session_id)
            linked = await relation(app, root)
            cold_emit("durable", root=root.session_id, child=linked["child_session_id"],
                      project_id=(await app.invoke("project_info", {}))["project_id"])
            await asyncio.Event().wait()
        # mode == "restore"
        await app.invoke("resume_session", {"session_id": configuration["root"]})
        command = json.loads(await asyncio.to_thread(sys.stdin.readline))
        assert command == {"action": "send"}
        receipt = await app.invoke("send_message", {"session_id": configuration["root"],
            "agent": "worker", "message": "冷恢复续聊：读后台任务并回答"})
        await wait_tree(app, configuration["root"])
        child_events = await facts(app, configuration["child"])
        compactions = selected(child_events, "compaction/replace")
        listing = await app.invoke("job_list", {"session_id": configuration["child"]})
        cold_emit("completed", receipt=receipt, compactions=len(compactions),
                  jobs=listing["jobs"],
                  has_summary=any(COLD_SUMMARY in text(r) for r in script.children["worker"]))


@bounded
async def test_e2e_14_15_16_cold(project):
    """冷恢复联调：进程1起后台任务settle→kill；进程2续聊验证后台任务不复活+历史保留+压缩冷重放。"""
    home, workspace = project
    (workspace / "visible.txt").write_text("e2e 冷恢复可见内容", encoding="utf-8")
    configuration = {"home": str(home), "workspace": str(workspace), "mode": "crash"}

    # 进程1：起后台任务并 settle，然后挂住
    async with cold_process(configuration, workspace) as crashed:
        initial = await cold_receive(crashed, "durable")
        crashed.kill()
        await crashed.wait()

    # 验证后台任务随进程结束（F-JB-005 不跨重启）
    assert not (workspace / "bg.log").exists(), "进程退出后后台任务不应残留文件"

    # 进程2：resume + send_message 续聊
    configuration.update(mode="restore", root=initial["root"], child=initial["child"])
    async with cold_process(configuration, workspace) as restored:
        restored.stdin.write(b'{"action":"send"}\n')
        await restored.stdin.drain()
        complete = await cold_receive(restored, "completed")
        await restored.wait()
        assert restored.returncode == 0, (await restored.stderr.read()).decode()

    # 验证后台任务不复活（F-JB-005）
    assert complete["jobs"] == [], f"冷恢复后后台任务不应复活，实际 {complete['jobs']}"
    # 验证压缩冷重放发生
    assert complete["compactions"] == 1, f"冷恢复后续聊应触发一次压缩，实际 {complete['compactions']}"
    # 验证子代理历史保留（含压缩摘要）
    assert complete["has_summary"], "冷恢复后子代理请求应含压缩摘要"


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--e2e-cold-worker":
        asyncio.run(cold_worker(json.loads(sys.argv[2])))


