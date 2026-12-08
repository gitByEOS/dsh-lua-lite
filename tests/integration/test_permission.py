"""安装包权限验收：真实系统文件效果与父子硬上限。"""

import asyncio
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
import sys

import pytest
from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application

_SPEC = spec_from_file_location("permission_jobs_support", Path(__file__).with_name("test_jobs_support.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
installed_wheel, project, bounded = support.installed_wheel, support.project, support.bounded
MODES = ("read-only", "workspace-write", "danger-full-access")


@bounded
async def test_ac_pm_001(tmp_path):
    for mode in MODES:
        base = tmp_path / mode
        workspace = base / "workspace"
        workspace.mkdir(parents=True)
        outside = base / "outside.txt"
        outside.write_text("根外可读", encoding="utf-8")
        (workspace / "escape").symlink_to(base, target_is_directory=True)
        python = support.quote(sys.executable)
        script = "from pathlib import Path; Path('python.txt').write_text('子解释器')"
        command = (
            "printf '根内' > inside.txt; "
            f"printf '绝对路径' > {support.quote(base / 'absolute.txt')}; "
            "printf '父路径' > ../parent.txt; printf '符号链接' > escape/symlink.txt; "
            f"{python} -c {support.quote(script)}; cat {support.quote(outside)}"
        )
        model = support.ToolDialogue()
        async with open_application(ApplicationSpec(project_home=base / "home", workspace=workspace,
                                                    permission_mode=mode, model_transport=model)) as app:
            _, outcome = await support.shell(app, model, command)
            assert "根外可读" in outcome["stdout"]
        assert (workspace / "inside.txt").exists() == (mode != "read-only")
        assert (workspace / "python.txt").exists() == (mode != "read-only")
        for name in ("absolute.txt", "parent.txt", "symlink.txt"):
            assert (base / name).exists() == (mode == "danger-full-access"), (mode, name)


POLICY_CATALOG = r'''
local catalog = require("profiles.backend")
catalog.plugins["test-policy"] = { setup = function(ctx)
    ctx:provide("permission_policy", function(request)
        if request.operation == "bash" then return "%s" end
        return "allow"
    end)
end }
return catalog
'''


def policy_options(decision):
    return {"catalog_source": POLICY_CATALOG % decision, "caller_overlay": [
        {"op": "replace", "id": "permission-policy", "plugin": "test-policy"}]}


@pytest.mark.parametrize("fault", ("missing", "nonzero", "timeout"))
@bounded
async def test_ac_pm_002(project, monkeypatch, fault):
    home, workspace = project
    model = support.ToolDialogue()
    actual = asyncio.create_subprocess_exec
    probes = []
    probe_gate = None
    if fault == "timeout":
        path = workspace / "probe-gate"
        os.mkfifo(path)
        probe_gate = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    async def absent(*arguments, **options):
        runner = Path(str(arguments[0])).name
        if runner in {"sandbox-exec", "bwrap"}:
            probes.append(arguments)
            assert arguments[-2:] == ("-c", ":"), "只能在固定无副作用探测处注入"
            if fault == "missing":
                raise FileNotFoundError("验收runner不可用")
            replacement = ":" if fault == "timeout" else "exit 71"
            command = f"read -r value < {support.quote(workspace / 'probe-gate')}" if fault == "timeout" else replacement
            return await actual("/bin/bash", "--noprofile", "--norc", "-c", command, **options)
        return await actual(*arguments, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", absent)
    try:
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                permission_mode="workspace-write", model_transport=model)) as app:
            owner, returned = await model.run(app, support.call("bash", {
                "command": "printf 不得执行 > forbidden.txt", "background": True}))
            assert returned["bash"]["state"] == "failed" and "value" not in returned["bash"]
            assert not support.selected(await support.events(app, owner.session_id), "job/registered")
            assert not (workspace / "forbidden.txt").exists()
    finally:
        if probe_gate is not None:
            os.close(probe_gate)
    assert probes, "必须确实触发runner不可用，而非在无关前置检查失败"


@bounded
async def test_ac_pm_007(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model, **policy_options("deny"))) as app:
        owner, returned = await model.run(app, support.call("bash", {
            "command": "printf 不得执行 > forbidden.txt", "background": True}))
        assert returned["bash"] == {"state": "failed", "code": "permission_denied"}
        assert not support.selected(await support.events(app, owner.session_id), "job/registered")
        assert not (workspace / "forbidden.txt").exists()


@pytest.mark.parametrize("preset,mode,approval", (("workspace-write", "workspace-write", "ask"),
    ("danger-full-access", "danger-full-access", "never")))
@bounded
async def test_ac_pm_003(project, preset, mode, approval):
    home, workspace = project
    outcomes = []
    for options in ({"permission_preset": preset}, {"permission_mode": mode, "approval_policy": approval}):
        model = support.ToolDialogue()
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                model_transport=model, **options)) as app:
            _, outcome = await support.shell(app, model, "printf 预设效果 > preset.txt; printf 双值等价")
            outcomes.append(outcome)
    assert outcomes[0] == outcomes[1] and (workspace / "preset.txt").read_text() == "预设效果"


@bounded
async def test_ac_pm_008(project):
    home, workspace = project
    preset, mode, approval = "workspace-write", "workspace-write", "ask"
    invalid = [({"permission_preset": value}, "invalid_permission_preset")
               for value in ("auto", "custom", "unknown")]
    invalid += [({"permission_mode": "full"}, "invalid_permission_mode"),
        ({"approval_policy": "always"}, "invalid_approval_policy"),
        ({"permission_preset": preset, "permission_mode": mode}, "permission_configuration_conflict"),
        ({"permission_preset": preset, "approval_policy": approval}, "permission_configuration_conflict")]
    for options, code in invalid:
        requests = []
        async def forbidden(request):
            requests.append(request)
            yield "不应执行"
        with pytest.raises(ApplicationError) as issue:
            async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                    model_transport=forbidden, **options)) as app:
                await app.start_turn(RunInput("非法配置不得开始"))
        assert issue.value.code == code and not requests


@pytest.mark.parametrize("decision", ("allow", "deny", "cancel"))
@bounded
async def test_ac_pm_004(project, decision):
    await approval_case(project, decision)


@bounded
async def test_ac_pm_009(project):
    await approval_case(project, "never")


@bounded
async def test_ac_pm_010(project):
    await approval_case(project, "child")


async def approval_case(project, decision):
    home, workspace = project
    if decision == "child":
        captures = []
        async def model(request):
            is_child = any(item.get("source", {}).get("kind") == "agent-message" for item in request["messages"])
            if not support.results(request):
                yield support.batch(support.call("bash", {"command": "printf 不得执行 > child-denied.txt"}) if is_child else
                    support.call("subagent", {"name": "approval-child", "description": "子待审应拒绝", "prompt": "验证待审子"}))
            else:
                if is_child:
                    captures.append(support.results(request)[-1]["result"])
                yield "子待审已拒绝"
        async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
                permission_mode="danger-full-access", approval_policy="ask", model_transport=model,
                **policy_options("requires_approval"))) as app:
            root = await app.start_turn(RunInput("子不继承父待审响应"))
            await app.invoke("wait", {"session_id": root.session_id})
            assert captures == [{"state": "failed", "code": "permission_denied"}]
            assert not (workspace / "child-denied.txt").exists()
        return
    model = support.ToolDialogue()
    spec = ApplicationSpec(project_home=home, workspace=workspace, model_transport=model,
        permission_mode="read-only", approval_policy="never" if decision == "never" else "ask",
        **policy_options("requires_approval"))
    async with open_application(spec) as app:
        prompt = "审批前不可创建文件"
        model.commands[prompt] = support.batch(support.call("bash", {
            "command": "printf 不得越硬上限 > forbidden.txt"}))
        handle = await app.start_turn(RunInput(prompt))
        approvals = []
        async for frame in handle.frames():
            if frame["kind"] != "approval_requested":
                continue
            approvals.append(frame)
            assert not (workspace / "forbidden.txt").exists()
            if decision == "cancel":
                await app.cancel_turn(handle.session_id, handle.turn_id)
            else:
                assert await app.respond_approval(frame["request_id"], decision)
        outcome = await handle.result()
        assert bool(approvals) == (decision != "never")
        assert not (workspace / "forbidden.txt").exists(), "允许审批也不能放宽只读硬沙箱"
        if decision == "cancel":
            assert outcome["state"] == "cancelled"
        else:
            assert outcome["state"] == "succeeded"
            matching = [request for request in model.requests if request["turn_id"] == handle.turn_id]
            result = support.tool_result(matching[-1], "bash")
            if decision != "allow":
                assert result == {"state": "failed", "code": "permission_denied"}


@bounded
async def test_ac_pm_005(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace, model_transport=model)) as app:
        handle, returned = await model.run(app, support.call("read_file", {"name": "visible.txt"}),
            support.call("create_file", {"name": "forbidden.txt", "text": "不得默认可写"}))
        assert support.successful(returned["read_file"])["text"] == "原始内容"
        assert returned["create_file"] == {"state": "failed", "code": "permission_denied"}
        effective = await app.invoke("permission_options", {})
        assert effective == {"permission_mode": "read-only", "approval_policy": "ask"}


@pytest.mark.parametrize("mode", ("workspace-write", "danger-full-access"))
@bounded
async def test_ac_pm_011(project, mode):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode=mode, model_transport=model)) as app:
        first, read = await model.run(app, support.call("read_file", {"name": "visible.txt"}))
        previous = support.successful(read["read_file"])
        _, edited = await model.run(app, support.call("edit_file", {"name": "visible.txt",
            "old_text": previous["text"], "new_text": "原子修改" + mode,
            "expected_sha256": previous["sha256"]}), session_id=first.session_id)
        support.successful(edited["edit_file"])
        _, escaped = await model.run(app, support.call("create_file", {
            "name": "../forbidden.txt", "text": "full不扩大文件工具路径"}), session_id=first.session_id)
        assert escaped["create_file"]["state"] == "failed"
    assert not (workspace.parent / "forbidden.txt").exists()


@bounded
async def test_ac_pm_012(project):
    home, workspace = project

    async def respond(request, writer):
        outputs = [entry for entry in request["input"] if entry.get("type") == "function_call_output"]
        if not outputs:
            await support.send_response(writer, calls=[support.call("create_file", {"name": "default-cli.txt", "text": "不可写"})])
            return
        assert json.loads(outputs[-1]["output"]) == {"state": "failed", "code": "permission_denied"}
        await support.send_response(writer, text="默认权限已拒绝写入")
    async with support.gateway(respond) as (endpoint, _):
        process = await support.cli(workspace, home, endpoint)
        stdout, stderr = await asyncio.wait_for(process.communicate(), 15)
        assert process.returncode == 0, stderr.decode()
        assert not (workspace / "default-cli.txt").exists()
        assert len([json.loads(line) for line in stdout.splitlines() if json.loads(line)["kind"] == "result"]) == 1


@bounded
async def test_ac_pm_006(project):
    home, workspace = project
    model = support.ToolDialogue()
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model)) as app:
        first, result = await support.shell(app, model, "export OLD_FULL=alive; printf '%s' \"$$\"")
        pid = int(result["stdout"])
        assert support.is_alive(pid)
    assert not support.is_alive(pid)
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="read-only", model_transport=model)) as app:
        await app.invoke("resume_session", {"session_id": first.session_id})
        try:
            _, returned = await model.run(app, support.call("bash", {"command":
                "printf '%s' \"${OLD_FULL-clean}\"; printf 越权 > ../forbidden.txt"}), session_id=first.session_id)
        except ApplicationError as issue:
            assert issue.code == "permission_denied"
        else:
            outcome = returned["bash"]
            if outcome["state"] == "failed":
                assert outcome["code"] == "permission_denied"
            else:
                assert support.successful(outcome)["stdout"] == "clean"
        assert not (workspace.parent / "forbidden.txt").exists()


@pytest.mark.parametrize("parent_mode", MODES)
@pytest.mark.parametrize("child_mode", MODES)
@bounded
async def test_ac_sa_040(project, parent_mode, child_mode):
    home, workspace = project
    children, requests = [], []

    async def model(request):
        requests.append(request)
        if any(item.get("source", {}).get("kind") == "agent-message" for item in request["messages"]):
            children.append(request)
            yield "合法权限子已完成"
        else:
            latest = next(item for item in reversed(request["messages"]) if item["role"] == "user")
            call_id = "retry-child" if "再试" in latest.get("text", "") else "create-child"
            if not latest.get("source") and not any(item.get("tool_call_id") == call_id for item in support.results(request)):
                yield support.batch(support.call("subagent", {
                    "name": "permission-child", "description": "验证创建权限上限", "prompt": "权限独立任务"}, call_id))
            else:
                yield "父已处理创建回执"

    spec = ApplicationSpec(project_home=home, workspace=workspace, permission_mode=parent_mode,
        model_transport=model, caller_overlay=[{"op": "replace", "id": "subagent", "plugin": "subagent",
            "config": {"permission_mode": child_mode, "max_active_subagents": 1}}])
    async with open_application(spec) as app:
        root = await app.start_turn(RunInput("父子权限创建矩阵"))
        await app.invoke("wait", {"session_id": root.session_id})
        facts = await support.events(app, root.session_id)
        returned = support.selected(facts, "tool_result")[0]["result"]
        listing = await app.invoke("list_sessions", {"project_id": (await app.invoke("project_info", {}))["project_id"]})
        if MODES.index(child_mode) > MODES.index(parent_mode):
            assert returned == {"state": "failed", "code": "permission_denied"}
            assert not children and len(listing["sessions"]) == 1
            assert not support.selected(facts, "subagent/catalog")
            again = await app.start_turn(RunInput("父子权限创建矩阵再试", session_id=root.session_id))
            await again.result()
            retried = support.selected(await support.events(app, root.session_id), "tool_result")
            assert len(retried) == 2 and retried[-1]["result"] == returned
            assert not children
        else:
            support.successful(returned)
            assert len(children) == 1 and len(listing["sessions"]) == 2
            child_facts = await support.events(app, children[0]["session_id"])
            descriptor = support.selected(child_facts, "subagent/descriptor")
            assert len(descriptor) == 1 and descriptor[0]["permission_mode"] == child_mode


@asynccontextmanager
async def permission_process(configuration, workspace):
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    child = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
        "--permission-worker", json.dumps(configuration), cwd=workspace, env=environment,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=8 * 1024 * 1024)
    try:
        yield child
    finally:
        if child.returncode is None:
            child.kill()
        await child.communicate()


async def permission_worker(configuration):
    home, workspace = Path(configuration["home"]), Path(configuration["workspace"])
    requests = []
    target = configuration["child"]
    async def model(request):
        requests.append(request)
        if request["session_id"] == target:
            latest = next(item for item in reversed(request["messages"]) if item["role"] == "user")
            suffix = latest.get("source", {}).get("message_id", "initial")
            call_id = "permission-" + hashlib.sha256(suffix.encode()).hexdigest()[:24]
            if not any(item.get("tool_call_id") == call_id for item in support.results(request)):
                yield support.batch(support.call("bash", {"command":
                    "printf '%s' \"${FROM_ORIGINAL-clean}\"; printf 内写 > resumed-inside.txt; "
                    "printf 外写 > ../resumed-outside.txt"}, call_id))
            else:
                yield "续聊权限已核验"
        else:
            yield "父已处理续聊"
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode=configuration["host_mode"], model_transport=model)) as app:
        before = await support.events(app, target)
        await app.invoke("resume_session", {"session_id": configuration["root"]})
        assert not requests, "恢复只能读取事实，不得自动执行"
        try:
            await app.invoke("send_message", {"session_id": configuration["root"], "agent": target,
                                               "message": "在新进程按原权限继续"})
            await app.invoke("wait", {"session_id": configuration["root"]})
            code = None
        except ApplicationError as issue:
            code = issue.code
        after = await support.events(app, target)
        assert support.selected(before, "subagent/descriptor") == support.selected(after, "subagent/descriptor")
        print(json.dumps({"requests": requests, "facts": after, "code": code}, ensure_ascii=False), flush=True)


@pytest.mark.parametrize("child_mode", ("read-only", "workspace-write"))
@bounded
async def test_ac_sa_041(project, child_mode):
    await restored_permission_case(project, child_mode, "danger-full-access")


@pytest.mark.parametrize("host_mode", ("read-only", "workspace-write"))
@bounded
async def test_ac_sa_042(project, host_mode):
    await restored_permission_case(project, "danger-full-access", host_mode)


async def restored_permission_case(project, child_mode, host_mode):
    home, workspace = project
    child_ids = []
    async def model(request):
        is_child = any(item.get("source", {}).get("kind") == "agent-message"
                       and "原档子任务" in item.get("text", "") for item in request["messages"])
        if is_child:
            child_ids.append(request["session_id"])
            if not support.results(request):
                yield support.batch(support.call("bash", {"command": "export FROM_ORIGINAL=secret; printf 首轮已执行"}))
            else:
                yield "首轮子完成"
        elif not support.results(request):
            yield support.batch(support.call("subagent", {"name": "permission-original",
                "description": "验证恢复原档", "prompt": "原档子任务"}))
        else:
            yield "父已接纳首轮"
    async with open_application(ApplicationSpec(project_home=home, workspace=workspace,
            permission_mode="danger-full-access", model_transport=model, caller_overlay=[{
                "op": "replace", "id": "subagent", "plugin": "subagent", "config": {"permission_mode": child_mode}}])) as app:
        root = await app.start_turn(RunInput("创建保留权限的子"))
        await app.invoke("wait", {"session_id": root.session_id})
        assert child_ids
        child_id = child_ids[0]
        original = support.selected(await support.events(app, child_id), "subagent/descriptor")
        assert original[0]["permission_mode"] == child_mode
    configuration = {"home": str(home), "workspace": str(workspace), "root": root.session_id,
        "child": child_id, "host_mode": host_mode}
    async with permission_process(configuration, workspace) as child:
        line = await asyncio.wait_for(child.stdout.readline(), 20)
        assert line, (await child.stderr.read()).decode()
        restored = json.loads(line)
        await child.wait()
        assert child.returncode == 0, (await child.stderr.read()).decode()
    assert support.selected(restored["facts"], "subagent/descriptor") == original
    if child_mode == "danger-full-access":
        assert restored["code"] == "permission_denied"
        assert not restored["requests"]
    else:
        assert restored["code"] is None
        child_requests = [item for item in restored["requests"] if item["session_id"] == child_id]
        assert child_requests
        final = support.results(child_requests[-1])[-1]["result"]
        result = support.successful(final)
        assert result["stdout"] == "clean", "新进程不得保留旧Shell环境"
    assert (workspace / "resumed-inside.txt").exists() == (child_mode == "workspace-write")
    assert not (workspace.parent / "resumed-outside.txt").exists()


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--permission-worker":
    asyncio.run(permission_worker(json.loads(sys.argv[2])))
