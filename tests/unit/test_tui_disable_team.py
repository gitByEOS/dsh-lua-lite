"""TUI 关闭团队模式的参数与装配。"""

import asyncio

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.channels import tui
from dsh_lua.host.configuration import disable_team_overlay


def test_ac_ui_163(tmp_path, capsys):
    args = tui._parser().parse_args(["--workspace", str(tmp_path), "--disable-team-mode"])
    assert args.disable_team_mode is True
    code = tui.main(["--project", "closed-history", "--disable-team-mode"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == "只读历史不关闭团队模式\n"
    assert "选择模型" not in captured.out
    assert "请在POSIX交互终端运行此命令" not in captured.err


def test_ac_ui_164(tmp_path):
    assembly = disable_team_overlay({})
    item = assembly["caller_overlay"][0]
    assert item["id"] == "agent-team"
    assert item["config"] == {"defaultEnabled": False, "forceDisabled": True}
    merged = disable_team_overlay({"caller_overlay": [{
        "op": "replace", "id": "agent-team", "plugin": "agent-team",
        "config": {"defaultEnabled": True, "maxTasks": 8},
    }]})
    assert merged["caller_overlay"][0]["config"] == {
        "defaultEnabled": False, "forceDisabled": True, "maxTasks": 8,
    }
    team = {"team_task_create", "team_task_get", "team_task_list", "team_task_update"}
    seen = []

    async def model(request):
        seen.append({tool["name"] for tool in request.get("tools") or []})
        yield "看到工具"

    async def run():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        spec = ApplicationSpec(
            workspace=workspace, project_home=tmp_path / "home", model_transport=model,
            caller_overlay=assembly["caller_overlay"],
        )
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput("看工具"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    assert seen and not seen[0] & team


def test_ac_ui_165(tmp_path):
    args = tui._parser().parse_args(["--workspace", str(tmp_path), "--tls-trust", str(tmp_path / "ca.pem")])
    assert args.tls_trust == tmp_path / "ca.pem"
    history = tui._parser().parse_args(["--project", "closed-history", "--tls-trust", str(tmp_path / "ca.pem")])
    assert history.project == "closed-history"
    assert history.tls_trust == tmp_path / "ca.pem"
