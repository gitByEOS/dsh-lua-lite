"""用户主目录技能与规则。"""

import asyncio
from pathlib import Path

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.host import user_agents
from dsh_lua.host.tool_process import ToolProcesses


def _home(tmp_path):
    root = tmp_path / "home" / ".agents"
    (root / "skills" / "home-only").mkdir(parents=True, exist_ok=True)
    (root / "skills" / "demo").mkdir(parents=True, exist_ok=True)
    (root / "rules").mkdir(exist_ok=True)
    (root / "skills" / "home-only" / "SKILL.md").write_text("主目录技能", encoding="utf-8")
    (root / "skills" / "demo" / "SKILL.md").write_text("主目录同名", encoding="utf-8")
    linked = root / "skills" / "linked"
    if not linked.exists():
        linked.symlink_to(tmp_path)
    (root / "rules" / "beta.md").write_text("乙规则", encoding="utf-8")
    (root / "rules" / "alpha.md").write_text("甲规则", encoding="utf-8")
    (root / "rules" / "skip.txt").write_text("不是规则", encoding="utf-8")
    rule_link = root / "rules" / "link.md"
    if not rule_link.exists():
        rule_link.symlink_to(root / "rules" / "alpha.md")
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
    developers = [item["text"] for item in seen[0]["messages"] if item["role"] == "developer"]
    assert developers[0].startswith("<system-reminder>\n[alpha.md]\n甲规则")
    assert developers[0].index("[beta.md]\n乙规则") < developers[0].index("[link.md]\n甲规则")
    assert "本会话可以使用团队任务板" not in developers[0]
    assert developers[1].startswith("<system-reminder>\n本会话可以使用团队任务板")
    assert "<available_skills>" not in "".join(developers)
    assert "不是规则" not in developers[0]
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
    developers = [item["text"] for item in seen[0]["messages"] if item["role"] == "developer"]
    text = developers[0]
    assert text.startswith("<system-reminder>\n[alpha.md]\n工作区甲")
    assert text.index("[beta.md]\n工作区乙") < text.index("[gamma.md]\n主目录丙")
    assert "本会话可以使用团队任务板" not in text
    assert developers[1].startswith("<system-reminder>\n本会话可以使用团队任务板")
    assert text.count("工作区甲") == 2
    assert "[link.md]\n工作区甲" in text
    assert "甲规则" not in text and "乙规则" not in text and "被盖住的甲" not in text and "不是规则" not in text


def test_ac_tl_037(tmp_path, monkeypatch):
    home = tmp_path / "home"
    agents = home / ".agents"
    (agents / "skills" / "kept").mkdir(parents=True)
    (agents / "skills" / "linked-dir").symlink_to(tmp_path)
    (agents / "rules").mkdir()
    outside_home = tmp_path / "outside-home.md"
    outside_home.write_text("家外", encoding="utf-8")
    (home / "kept.md").write_text("家里的技能", encoding="utf-8")
    (agents / "skills" / "kept" / "SKILL.md").symlink_to(home / "kept.md")
    (agents / "rules" / "home-link.md").symlink_to(home / "kept.md")
    (agents / "rules" / "escape.md").symlink_to(outside_home)
    monkeypatch.setattr(user_agents, "agents_root", lambda: agents)

    workspace = tmp_path / "workspace"
    notes = workspace / "notes"
    notes.mkdir(parents=True)
    (notes / "body.md").write_text("区内正文", encoding="utf-8")
    skill = workspace / ".dsh" / "skills" / "alias"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").symlink_to(notes / "body.md")
    rules = workspace / ".dsh" / "rules"
    rules.mkdir(parents=True)
    (rules / "inside.md").symlink_to(notes / "body.md")
    (rules / "outside.md").symlink_to(outside_home)
    (agents / "rules" / "repo.md").symlink_to(notes / "body.md")

    async def read():
        reader = ToolProcesses(workspace, "read-only")
        try:
            assert reader.capability("read_skill", {"name": "alias"})["value"]["text"] == "区内正文"
            assert reader.capability("read_skill", {"name": "kept"})["value"]["text"] == "家里的技能"
            assert reader.capability("read_skill", {"name": "linked-dir"})["state"] == "failed"
        finally:
            await reader.aclose()

    asyncio.run(read())
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def turn():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看链接规则"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(turn(), 15))
    text = seen[0]["messages"][0]["text"]
    assert "[inside.md]\n区内正文" in text
    assert "[home-link.md]\n家里的技能" in text
    assert "家外" not in text and "[repo.md]" not in text and "[outside.md]" not in text


def test_ac_tl_038(tmp_path, monkeypatch):
    home = tmp_path / "home"
    agents = home / ".agents"
    library = home / "library" / "home-folded"
    library.mkdir(parents=True)
    (library / "SKILL.md").write_text("家里目录链", encoding="utf-8")
    (agents / "skills").mkdir(parents=True)
    (agents / "skills" / "home-folded").symlink_to(library)
    outside = tmp_path / "outside-skill"
    outside.mkdir()
    (outside / "SKILL.md").write_text("家外目录", encoding="utf-8")
    (agents / "skills" / "escaped").symlink_to(outside)
    monkeypatch.setattr(user_agents, "agents_root", lambda: agents)

    workspace = tmp_path / "workspace"
    project_body = workspace / "library" / "folded"
    agents_body = workspace / "library" / "agents-folded"
    project_body.mkdir(parents=True)
    agents_body.mkdir(parents=True)
    (project_body / "SKILL.md").write_text("工作区目录链", encoding="utf-8")
    (agents_body / "SKILL.md").write_text("第二处目录链", encoding="utf-8")
    (workspace / ".dsh" / "skills").mkdir(parents=True)
    (workspace / ".agents" / "skills").mkdir(parents=True)
    (workspace / ".dsh" / "skills" / "folded").symlink_to(project_body)
    (workspace / ".agents" / "skills" / "agents-folded").symlink_to(agents_body)
    (workspace / ".dsh" / "skills" / "escaped").symlink_to(outside)
    (agents / "skills" / "into-repo").symlink_to(project_body)

    async def read():
        reader = ToolProcesses(workspace, "read-only")
        try:
            folded = reader.capability("read_skill", {"name": "folded"})
            assert folded["value"]["text"] == "工作区目录链"
            assert folded["value"]["path"] == ".dsh/skills/folded/SKILL.md"
            second = reader.capability("read_skill", {"name": "agents-folded"})
            assert second["value"]["text"] == "第二处目录链"
            home_skill = reader.capability("read_skill", {"name": "home-folded"})
            assert home_skill["value"]["text"] == "家里目录链"
            for name in ("escaped", "into-repo"):
                assert reader.capability("read_skill", {"name": name})["state"] == "failed"
        finally:
            await reader.aclose()

    asyncio.run(read())


def _skill(directory, name, description, body, extra=""):
    folder = directory / name
    folder.mkdir(parents=True)
    header = f"---\nname: {name}\ndescription: {description}\n"
    if extra:
        header += extra + "\n"
    folder.joinpath("SKILL.md").write_text(header + f"---\n\n{body}\n", encoding="utf-8")


def _developers(request):
    return [item["text"] for item in request["messages"] if item["role"] == "developer"]


def _catalog(request):
    return next(text for text in _developers(request) if "<available_skills>" in text)


def test_ac_tl_039(tmp_path, monkeypatch):
    home = tmp_path / "home"
    agents = home / ".agents" / "skills"
    agents.mkdir(parents=True)
    _skill(agents, "gamma", "主目录技能", "主目录正文不应进目录")
    monkeypatch.setattr(user_agents, "agents_root", lambda: home / ".agents")
    workspace = tmp_path / "workspace"
    _skill(workspace / ".dsh" / "skills", "alpha", "工作区技能", "工作区正文不应进目录")
    seen = []

    async def model(request):
        seen.append(request)
        if len(seen) == 1:
            yield {"kind": "tool_calls", "calls": [
                {"id": "skill", "name": "read_skill", "arguments": {"name": "alpha"}},
            ]}
            return
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("用技能"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    first = _catalog(seen[0])
    second = _catalog(seen[1])
    assert first.startswith("<system-reminder>\n技能是一组可复用的任务说明。本会话可用的技能如下：")
    assert "先用 `read_skill` 读取同名技能" in first and "A skill is a reusable" not in first
    assert first.rstrip().endswith("</system-reminder>")
    assert "- `alpha`: 工作区技能" in first and "- `gamma`: 主目录技能" in first
    assert "工作区正文不应进目录" not in first and "主目录正文不应进目录" not in first
    assert "- `alpha`: 工作区技能" in second and "工作区正文不应进目录" not in second
    tool = next(item for item in seen[1]["messages"] if item["role"] == "tool")
    assert "工作区正文不应进目录" in tool["result"]["value"]["text"]
    assert all("工作区技能" not in item.get("text", "") for item in seen[0]["messages"] if item["role"] == "user")


def test_ac_tl_040(tmp_path, monkeypatch):
    monkeypatch.setattr(user_agents, "agents_root", lambda: tmp_path / "home" / ".agents")
    workspace = tmp_path / "workspace"
    _skill(workspace / ".dsh" / "skills", "alpha", "先找到的描述", "正文甲")
    _skill(workspace / ".agents" / "skills", "alpha", "被盖住的描述", "正文乙")
    plain = workspace / ".dsh" / "skills" / "plain"
    plain.mkdir(parents=True)
    (plain / "SKILL.md").write_text("没有描述的正文", encoding="utf-8")
    folded = workspace / ".dsh" / "skills" / "folded"
    folded.mkdir(parents=True)
    (folded / "SKILL.md").write_text("---\nname: folded\ndescription: |\n  折行描述不应进目录\n---\n\n折行正文\n", encoding="utf-8")
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看目录"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = _catalog(seen[0])
    assert "- `alpha`: 先找到的描述" in text
    assert "被盖住的描述" not in text and "`plain`" not in text and "没有描述的正文" not in text
    assert "`folded`" not in text and "折行描述不应进目录" not in text and "折行正文" not in text


def test_ac_tl_041(tmp_path, monkeypatch):
    monkeypatch.setattr(user_agents, "agents_root", lambda: tmp_path / "home" / ".agents")
    workspace = tmp_path / "workspace"
    _skill(workspace / ".dsh" / "skills", "hidden", "隐藏描述", "隐藏正文", "disable-model-invocation: true")
    _skill(workspace / ".agents" / "skills", "hidden", "下层描述", "下层正文")
    _skill(workspace / ".dsh" / "skills", "shown", "可见描述", "可见正文")
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        reader = ToolProcesses(workspace, "read-only")
        try:
            refused = reader.capability("read_skill", {"name": "hidden"})
            assert refused == {"state": "failed", "code": "skill_not_model_invocable"}
        finally:
            await reader.aclose()
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看隐藏"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = _catalog(seen[0])
    assert "- `shown`: 可见描述" in text
    assert "`hidden`" not in text and "隐藏描述" not in text and "下层描述" not in text


def test_ac_tl_042(tmp_path, monkeypatch):
    monkeypatch.setattr(user_agents, "agents_root", lambda: tmp_path / "home" / ".agents")
    workspace = tmp_path / "workspace"
    _skill(workspace / ".dsh" / "skills", "long", "短  描述 " + ("长" * 600), "正文")
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看长度"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = _catalog(seen[0])
    shown = "短 描述 " + ("长" * 492)
    assert f"- `long`: {shown}..." in text
    assert "长" * 498 not in text


def test_ac_tl_043(tmp_path, monkeypatch):
    home = tmp_path / "home" / ".agents"
    (home / "rules").mkdir(parents=True)
    (home / "rules" / "zh.md").write_text(
        "---\ndescription: 全链路使用中文\nversion: 1.0.2\nalwaysApply: true\n---\n\n回复使用简体中文\n",
        encoding="utf-8",
    )
    (home / "rules" / "open.md").write_text("---\ndescription: 没有结束行\n正文仍在\n", encoding="utf-8")
    (home / "rules" / "empty.md").write_text("---\ndescription: 只有头\nalwaysApply: true\n---\n", encoding="utf-8")
    monkeypatch.setattr(user_agents, "agents_root", lambda: home)
    workspace = tmp_path / "workspace"
    rules = workspace / ".dsh" / "rules"
    rules.mkdir(parents=True)
    (rules / "local.md").write_text(
        "---\ndescription: 工作区规则\nalwaysApply: true\n---\n\n工作区正文\n",
        encoding="utf-8",
    )
    seen = []

    async def model(request):
        seen.append(request)
        yield "好"

    async def run():
        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("看规则头"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))
    text = next(item["text"] for item in seen[0]["messages"] if item["role"] == "developer")
    assert "[zh.md]\n回复使用简体中文" in text
    assert "[local.md]\n工作区正文" in text
    assert "alwaysApply" not in text and "version:" not in text
    assert "全链路使用中文" not in text and "工作区规则" not in text and "[empty.md]" not in text
    assert "description: 没有结束行" in text and "正文仍在" in text
