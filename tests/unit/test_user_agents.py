"""用户主目录技能与规则。"""

import asyncio
from pathlib import Path

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.host import user_agents
from dsh_lua.host.tool_process import ToolProcesses


def _home(tmp_path):
    root = tmp_path / "home" / ".agents"
    (root / "skills" / "home-only").mkdir(parents=True)
    (root / "skills" / "demo").mkdir(parents=True)
    (root / "rules").mkdir()
    (root / "skills" / "home-only" / "SKILL.md").write_text("主目录技能", encoding="utf-8")
    (root / "skills" / "demo" / "SKILL.md").write_text("主目录同名", encoding="utf-8")
    (root / "skills" / "linked").symlink_to(tmp_path)
    (root / "rules" / "beta.md").write_text("乙规则", encoding="utf-8")
    (root / "rules" / "alpha.md").write_text("甲规则", encoding="utf-8")
    (root / "rules" / "skip.txt").write_text("不是规则", encoding="utf-8")
    (root / "rules" / "link.md").symlink_to(root / "rules" / "alpha.md")
    return root


def test_ac_tl_034(tmp_path, monkeypatch):
    monkeypatch.setattr(user_agents, "agents_root", lambda: _home(tmp_path))
    workspace = tmp_path / "workspace"
    project = workspace / ".dsh" / "skills" / "demo"
    project.mkdir(parents=True)
    project.joinpath("SKILL.md").write_text("工作区技能", encoding="utf-8")

    async def run():
        reader = ToolProcesses(workspace, "read-only")
        try:
            assert reader.capability("read_skill", {"name": "demo"})["value"]["text"] == "工作区技能"
            home = reader.capability("read_skill", {"name": "home-only"})
            assert home == {"state": "succeeded", "value": {
                "name": "home-only", "path": "~/.agents/skills/home-only/SKILL.md", "text": "主目录技能",
            }}
            assert reader.capability("read_skill", {"name": "linked"})["state"] == "failed"
        finally:
            await reader.aclose()

    asyncio.run(run())
    linked_root = tmp_path / "linked-agents"
    linked_root.symlink_to(tmp_path / "home" / ".agents")
    monkeypatch.setattr(user_agents, "agents_root", lambda: linked_root)
    assert user_agents.read_home_skill("home-only") is None


def test_ac_tl_035(tmp_path, monkeypatch):
    monkeypatch.setattr(user_agents, "agents_root", lambda: _home(tmp_path))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看规则"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = seen[0]["messages"][0]["text"]
    assert seen[0]["messages"][0]["role"] == "developer"
    assert text.startswith("[alpha.md]\n甲规则")
    assert text.index("[beta.md]\n乙规则") < text.index("本会话可以使用团队任务板")
    assert "不是规则" not in text and "甲规则" not in text[text.index("[beta.md]"):text.index("本会话")]
    assert all(item["role"] != "user" or "甲规则" not in item.get("text", "") for item in seen[0]["messages"])


def test_ac_tl_036(tmp_path, monkeypatch):
    home = _home(tmp_path)
    (home / "rules" / "gamma.md").write_text("主目录丙", encoding="utf-8")
    monkeypatch.setattr(user_agents, "agents_root", lambda: home)
    workspace = tmp_path / "workspace"
    dsh = workspace / ".dsh" / "rules"
    agents = workspace / ".agents" / "rules"
    dsh.mkdir(parents=True)
    agents.mkdir(parents=True)
    (dsh / "alpha.md").write_text("工作区甲", encoding="utf-8")
    (agents / "alpha.md").write_text("被盖住的甲", encoding="utf-8")
    (agents / "beta.md").write_text("工作区乙", encoding="utf-8")
    (dsh / "link.md").symlink_to(dsh / "alpha.md")
    (dsh / "skip.txt").write_text("不是规则", encoding="utf-8")
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看三处规则"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = seen[0]["messages"][0]["text"]
    assert text.startswith("[alpha.md]\n工作区甲")
    assert text.index("[beta.md]\n工作区乙") < text.index("[gamma.md]\n主目录丙")
    assert text.index("[gamma.md]\n主目录丙") < text.index("本会话可以使用团队任务板")
    assert text.count("工作区甲") == 1
    assert "甲规则" not in text and "乙规则" not in text and "被盖住的甲" not in text and "不是规则" not in text
