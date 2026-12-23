"""安装版 CLI 能看见并调用待办、目标；团队工具只在开启后出现。"""

import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


_cli = spec_from_file_location("planning_cli", Path(__file__).with_name("test_cli.py"))
cli = module_from_spec(_cli)
_cli.loader.exec_module(cli)
_persistence = spec_from_file_location("planning_persistence", Path(__file__).with_name("test_cli_persistence.py"))
persistence = module_from_spec(_persistence)
_persistence.loader.exec_module(persistence)
bounded, command, frames_from = persistence.bounded, persistence.command, persistence.frames_from
complete, endpoint, send = cli.complete, cli.endpoint, cli.send


ALWAYS = {"todo_write", "create_goal", "get_goal", "update_goal"}
TEAM = {"team_task_create", "team_task_get", "team_task_list", "team_task_update"}


def names_of(request):
    return {item["name"] for item in request.get("tools") or []}


def tool_call(name, call_id, arguments):
    return {"type": "function_call", "name": name, "call_id": call_id,
            "arguments": json.dumps(arguments, ensure_ascii=False)}


@bounded
async def test_ac_tm_035(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def reply(writer):
        await send(writer, complete("看到常驻工具"))

    configuration = tmp_path / "team-off.json"
    configuration.write_text(json.dumps({"caller_overlay": [{
        "op": "replace", "id": "agent-team", "plugin": "agent-team", "config": {"defaultEnabled": False},
    }]}), encoding="utf-8")
    async with endpoint(reply) as (url, requests):
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "规划工具模型"}
        async with command(tmp_path / "home", "run", "--workspace", str(workspace), "--config", str(configuration), "--format", "jsonl",
                           "--", "看有哪些工具", env=gateway) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, (stdout.decode(), stderr.decode())
    assert names_of(requests[0]) >= ALWAYS
    assert not names_of(requests[0]) & TEAM
    frames = frames_from(stdout)
    assert frames[-1]["kind"] == "result" and frames[-1]["state"] == "succeeded"


@bounded
async def test_ac_tm_034(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outcomes = {}

    async def reply(writer):
        request = requests[-1]
        blob = json.dumps(request, ensure_ascii=False)
        if "<goal_round>" in blob:
            await send(writer, complete("目标轮结束"))
            return
        outputs = [item for item in request["input"] if item.get("type") == "function_call_output"]
        if not outputs:
            assert names_of(request) >= ALWAYS | TEAM
            assert "本会话可以使用团队任务板。" in blob
            await send(writer, complete(output=[
                tool_call("todo_write", "todo-cli", {"todos": [{"content": "记下", "status": "pending"}]}),
                tool_call("create_goal", "goal-cli", {"objective": "把工具接上", "max_goal_rounds": 1}),
                tool_call("team_task_create", "team-cli", {"subject": "接线", "description": "确认任务板"}),
            ]))
            return
        fresh = {item["call_id"]: json.loads(item["output"]) for item in outputs}
        outcomes.update(fresh)
        if "get-cli" not in outcomes:
            goal = outcomes["goal-cli"]["value"]["goal"]
            task_id = outcomes["team-cli"]["value"]["id"]
            await send(writer, complete(output=[
                tool_call("get_goal", "get-cli", {}),
                tool_call("update_goal", "update-cli", {
                    "goal_id": goal["id"], "revision": goal["revision"], "action": "complete",
                }),
                tool_call("team_task_get", "team-get-cli", {"task_id": task_id}),
                tool_call("team_task_list", "team-list-cli", {}),
            ]))
            return
        await send(writer, complete("八个工具都返回了"))

    async with endpoint(reply) as (url, requests):
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "规划调用模型"}
        async with command(tmp_path / "home", "run", "--workspace", str(workspace),
                           "--format", "jsonl", "--", "请使用新工具", env=gateway) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, (stdout.decode(), stderr.decode(), outcomes)
    assert set(outcomes) == {
        "todo-cli", "goal-cli", "team-cli", "get-cli", "update-cli", "team-get-cli", "team-list-cli",
    }
    assert all(item["state"] == "succeeded" for item in outcomes.values()), outcomes
    assert outcomes["goal-cli"]["value"]["activation"] == "armed"
    assert outcomes["update-cli"]["value"]["goal"]["phase"] == "complete"
    assert outcomes["team-get-cli"]["value"]["id"] == outcomes["team-cli"]["value"]["id"]
    assert outcomes["team-list-cli"]["value"]["tasks"][0]["id"] == outcomes["team-cli"]["value"]["id"]
    frames = frames_from(stdout)
    assert frames[-1]["kind"] == "result" and frames[-1]["state"] == "succeeded"
    assert any(frame.get("event", {}).get("kind") == "team/mode" for frame in frames)


@bounded
async def test_ac_tm_036(tmp_path):
    from dsh_lua import ApplicationSpec, open_application

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    disabled = tmp_path / "off.json"
    disabled.write_text(json.dumps({"caller_overlay": [{
        "op": "replace", "id": "agent-team", "plugin": "agent-team", "config": {"defaultEnabled": False},
    }]}), encoding="utf-8")

    async def reply(writer):
        await send(writer, complete("旧根续聊"))

    async with endpoint(reply) as (url, requests):
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "恢复模型"}
        async with command(home, "run", "--workspace", str(workspace), "--config", str(disabled),
                           "--format", "jsonl", "--", "首次关闭", env=gateway) as first:
            stdout, stderr = await first.communicate()
            assert first.returncode == 0, stderr.decode()
        accepted = frames_from(stdout)[0]
        project, session = accepted["project_id"], accepted["session_id"]
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            before = await persistence.tree_events(app, project, session)
        assert not any(event["kind"] == "team/mode" for event in before)
        history = await persistence.result(home, "history", "show", "--project", project,
                                           "--session", session, "--tree", "--format", "jsonl")
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            after = await persistence.tree_events(app, project, session)
        assert before == after and len(requests) == 1
        async with command(home, "run", "--workspace", str(workspace), "--session", session,
                           "--format", "jsonl", "--", "按默认继续", env=gateway) as second:
            stdout, stderr = await second.communicate()
            assert second.returncode == 0, stderr.decode()
        assert names_of(requests[-1]) >= TEAM
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            continued = await persistence.tree_events(app, project, session)
        modes = [event for event in continued if event["kind"] == "team/mode"]
        assert len(modes) == 1 and modes[0]["enabled"] is True
        assert history["events"] == before


@bounded
async def test_ac_cl_046(tmp_path):
    from dsh_lua import ApplicationSpec, open_application

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"

    async def reply(writer):
        await send(writer, complete("看到工具"))

    async with endpoint(reply) as (url, requests):
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "关闭团队模型"}
        async with command(home, "run", "--workspace", str(workspace), "--disable-team-mode",
                           "--format", "jsonl", "--", "新会话关闭", env=gateway) as first:
            stdout, stderr = await first.communicate()
            assert first.returncode == 0, (stdout.decode(), stderr.decode())
        assert names_of(requests[0]) >= ALWAYS
        assert not names_of(requests[0]) & TEAM
        accepted = frames_from(stdout)[0]
        project, session = accepted["project_id"], accepted["session_id"]
        async with command(home, "run", "--workspace", str(workspace),
                           "--format", "jsonl", "--", "默认开启", env=gateway) as opened:
            stdout, stderr = await opened.communicate()
            assert opened.returncode == 0, stderr.decode()
        stored = frames_from(stdout)[0]["session_id"]
        stored_project = frames_from(stdout)[0]["project_id"]
        assert names_of(requests[-1]) >= TEAM
        async with command(home, "run", "--workspace", str(workspace), "--session", stored,
                           "--disable-team-mode", "--format", "jsonl", "--", "续跑关闭", env=gateway) as closed:
            stdout, stderr = await closed.communicate()
            assert closed.returncode == 0, stderr.decode()
        assert not names_of(requests[-1]) & TEAM
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            events = await persistence.tree_events(app, stored_project, stored)
        modes = [event for event in events if event["kind"] == "team/mode"]
        assert modes[-1]["enabled"] is False
        async with open_application(ApplicationSpec(profile="history", project_home=home)) as app:
            fresh = await persistence.tree_events(app, project, session)
        assert not any(event["kind"] == "team/mode" and event.get("enabled") is True for event in fresh)
