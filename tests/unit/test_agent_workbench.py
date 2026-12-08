"""安装版工作台的默认路径、入口参数和静态资源。"""

from pathlib import Path
import sys

import pytest

from dsh_lua.channels import agent_workbench


def test_default_cli_uses_the_running_environment(tmp_path, monkeypatch):
    interpreter = tmp_path / "environment" / "bin" / "python"
    monkeypatch.setattr(sys, "executable", str(interpreter))
    args = agent_workbench._parser().parse_args([])
    assert args.cli == interpreter.with_name("dsh-lua")
    assert args.workspace == Path.cwd()
    assert args.logs == Path(".claude/agent-workbench")


def test_explicit_paths_do_not_fall_back(tmp_path):
    args = agent_workbench._parser().parse_args([
        "--cli", str(tmp_path / "custom-cli"), "--workspace", str(tmp_path), "--port", "0",
    ])
    assert args.cli == tmp_path / "custom-cli" and args.workspace == tmp_path
    with pytest.raises(FileNotFoundError):
        agent_workbench.Manager(args.cli, args.workspace, tmp_path / "logs")


def test_page_is_an_installed_package_resource():
    assert "site-packages" in Path(agent_workbench.__file__).resolve().parts
    page = agent_workbench.PAGE.read_text(encoding="utf-8")
    assert "Agent工作台" in page and "AgentWorkbench" in page
    assert "X-Agent-Workbench" in page and "dsh-lua-workbench" in page
    assert "tests/e2e/loop_debug" not in page and "LoopDebug" not in page
