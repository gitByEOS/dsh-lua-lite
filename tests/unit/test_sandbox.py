"""平台沙箱必须由真实文件效果验证，所有写入局限临时目录。"""

import asyncio
import os
from pathlib import Path
import shlex
import sys
import tempfile

import pytest

from dsh_lua.api import ApplicationError
from dsh_lua.host import sandbox
from dsh_lua.host.sandbox import Sandbox, clean_environment
from dsh_lua.host.shell_process import ShellProcesses


async def ignore_output(channel, text):
    pass


def test_missing_workspace_and_unknown_mode_are_rejected(tmp_path):
    async def scenario():
        with pytest.raises(ApplicationError, match="shell_workspace_required"):
            await Sandbox(None, "read-only").prepare("read-only")
        with pytest.raises(ApplicationError, match="invalid_permission_mode"):
            Sandbox(tmp_path, "unknown")
        with pytest.raises(ApplicationError, match="invalid_permission_mode"):
            await Sandbox(tmp_path, "read-only").prepare("unknown")
    asyncio.run(scenario())


def test_environment_removes_shell_injection(monkeypatch):
    monkeypatch.setenv("BASH_ENV", "/forbidden")
    monkeypatch.setenv("ENV", "/forbidden")
    monkeypatch.setenv("BASH_FUNC_bad%%", "() { :; }")
    monkeypatch.setenv("legacy_function", "() { :; }")
    monkeypatch.setenv("PYTHONPATH", "/injected/python")
    monkeypatch.setenv("LD_PRELOAD", "/injected/loader.so")
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/injected/loader.dylib")
    monkeypatch.setenv("SECRET_TOKEN", "不得继承")
    monkeypatch.setenv("LC_CTYPE", "zh_CN.UTF-8")
    environment = clean_environment()
    assert "legacy_function" not in environment
    assert not {"PYTHONPATH", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "SECRET_TOKEN"} & environment.keys()
    assert environment["LC_CTYPE"] == "zh_CN.UTF-8"
    assert environment["HOME"] == os.environ["HOME"]
    assert environment["PATH"] == os.environ["PATH"]
    assert "BASH_ENV" not in environment and "ENV" not in environment
    assert not any(name.startswith("BASH_FUNC_") for name in environment)


def test_unsupported_backend_is_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "unsupported")
    async def scenario():
        with pytest.raises(ApplicationError, match="sandbox_unavailable"):
            await Sandbox(tmp_path, "read-only").prepare("read-only")
        profile = await Sandbox(tmp_path, "danger-full-access").prepare("danger-full-access")
        assert profile.backend == "bash"
    asyncio.run(scenario())


def test_seatbelt_uses_parameter_not_profile_interpolation(tmp_path):
    root = tmp_path / 'quoted" (allow file-write*) ; 中文'
    root.mkdir()
    policy = sandbox.launch_profile(root.resolve(), "workspace-write", platform="darwin")
    assert policy.backend == "seatbelt"
    assert "WORKSPACE=" + str(root.resolve()) in policy.arguments
    assert str(root.resolve()) not in policy.arguments[policy.arguments.index("-p") + 1]
    assert '(param "WORKSPACE")' in policy.arguments[policy.arguments.index("-p") + 1]


def test_ac_pm_013_linked_worktree_git_directory_is_writable_only_in_workspace_write(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    gitdir = repo / ".git"
    worktree = repo / ".agents" / "worktrees" / "topic"
    linked = gitdir / "worktrees" / "topic"
    linked.mkdir(parents=True)
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {linked}\n", encoding="utf-8")
    (worktree / "linked-marker").symlink_to(tmp_path / "elsewhere")
    escaped = worktree / "escape.git"
    escaped.symlink_to(tmp_path)

    assert sandbox.git_directory(worktree) == gitdir
    assert sandbox.git_directory(repo) is None
    read_only = sandbox.launch_profile(worktree, "read-only", platform="darwin")
    assert "GITDIR=" not in " ".join(read_only.arguments)
    writable = sandbox.launch_profile(worktree, "workspace-write", platform="darwin")
    policy = writable.arguments[writable.arguments.index("-p") + 1]
    assert '(param "GITDIR")' in policy and str(gitdir) not in policy
    assert "GITDIR=" + str(gitdir) in writable.arguments

    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/bwrap")
    linux = sandbox.launch_profile(worktree, "workspace-write", platform="linux")
    binds = [linux.arguments[index:index + 3] for index, item in enumerate(linux.arguments) if item == "--bind"]
    assert ("--bind", str(worktree), str(worktree)) in binds
    assert ("--bind", str(gitdir), str(gitdir)) in binds
    (worktree / ".git").unlink()
    (worktree / ".git").symlink_to(linked)
    assert sandbox.git_directory(worktree) is None
    assert sandbox.git_directory(escaped) is None


def test_bubblewrap_root_is_read_only_and_workspace_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/bwrap")
    profile = sandbox.launch_profile(tmp_path.resolve(), "workspace-write", platform="linux")
    assert profile.backend == "bubblewrap"
    arguments = profile.arguments
    assert "--die-with-parent" in arguments and "--unshare-pid" in arguments
    assert arguments[arguments.index("--ro-bind"):arguments.index("--ro-bind") + 3] == ("--ro-bind", "/", "/")
    assert arguments[arguments.index("--bind"):arguments.index("--bind") + 3] == ("--bind", str(tmp_path.resolve()), str(tmp_path.resolve()))
    assert arguments[arguments.index("--proc"):arguments.index("--proc") + 2] == ("--proc", "/proc")
    assert ("--tmpfs", "/tmp") in tuple(zip(arguments, arguments[1:]))
    assert ("--tmpfs", "/dev") in tuple(zip(arguments, arguments[1:]))
    assert arguments.count("--dev-bind") == 1
    assert arguments[arguments.index("--dev-bind"):arguments.index("--dev-bind") + 3] == ("--dev-bind", "/dev/null", "/dev/null")
    assert arguments[arguments.index("--remount-ro"):arguments.index("--remount-ro") + 2] == ("--remount-ro", "/proc")
    assert arguments[arguments.index("--dev-bind") + 3:arguments.index("--dev-bind") + 5] == ("--remount-ro", "/dev")


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_real_platform_file_effect_matrix(tmp_path, mode):
    base = Path.home() / f".dsh-lua-sandbox-{os.getpid()}"
    root = base / '工作区"root'
    outside = base / "outside"
    root.mkdir(parents=True)
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    paths = [root / "inside", outside / "absolute", root / ".." / "parent", root / "link" / "symbolic"]
    async def scenario():
        shells = ShellProcesses(root, "danger-full-access")
        try:
            assert (await shells.prepare(mode))["state"] == "available"
            for index, path in enumerate(paths):
                result = await shells.execute("owner", f"write-{index}", f"printf changed > {shlex.quote(str(path))}", mode, 2000, ignore_output)
                is_allowed = mode == "danger-full-access" or (mode == "workspace-write" and index == 0)
                assert (result["exit_code"] == 0) is is_allowed
                assert path.exists() is is_allowed
            python = shlex.quote(sys.executable)
            target = outside / "interpreter"
            source = f"from pathlib import Path; Path({str(target)!r}).write_text('changed')"
            result = await shells.execute("owner", "python", f"{python} -c {shlex.quote(source)}", mode, 2000, ignore_output)
            assert (result["exit_code"] == 0) is (mode == "danger-full-access")
            assert target.exists() is (mode == "danger-full-access")
            null = await shells.execute("owner", "null", "printf discarded > /dev/null", mode, 1000, ignore_output)
            assert null["exit_code"] == 0
        finally:
            await shells.aclose()
            for path in base.rglob("*"):
                if path.is_symlink() or path.is_file():
                    path.unlink(missing_ok=True)
            for path in sorted(base.rglob("*"), reverse=True):
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
            base.rmdir()
    asyncio.run(scenario())


def test_ac_pm_014(tmp_path):
    targets = []
    for directory in (Path("/tmp").resolve(), Path(tempfile.gettempdir()).resolve()):
        if directory not in {path.parent for path in targets}:
            targets.append(directory / f"dsh-lua-pm-014-{os.getpid()}-{len(targets)}")

    async def scenario():
        shells = ShellProcesses(tmp_path, "danger-full-access")
        try:
            for mode, allowed in (("read-only", False), ("workspace-write", True)):
                assert (await shells.prepare(mode))["state"] == "available"
                for index, path in enumerate(targets):
                    path.unlink(missing_ok=True)
                    result = await shells.execute(
                        mode, f"{mode}-{index}", f"printf changed > {shlex.quote(str(path))}",
                        mode, 2000, ignore_output)
                    assert (result["exit_code"] == 0) is allowed
                    assert path.exists() is allowed
        finally:
            for path in targets:
                path.unlink(missing_ok=True)
            await shells.aclose()

    asyncio.run(scenario())


def test_ac_pm_015(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/bwrap")
    root = tmp_path.resolve()
    writable = sandbox.launch_profile(root, "workspace-write", platform="linux")
    read_only = sandbox.launch_profile(root, "read-only", platform="linux")
    assert ("--tmpfs", "/tmp") in tuple(zip(writable.arguments, writable.arguments[1:]))
    assert ("--tmpfs", "/tmp") not in tuple(zip(read_only.arguments, read_only.arguments[1:]))
    host_temp = str(Path(tempfile.gettempdir()).resolve())
    binds = [writable.arguments[index:index + 3] for index, item in enumerate(writable.arguments) if item == "--bind"]
    assert ("--bind", str(root), str(root)) in binds
    assert all(item[1] != host_temp for item in binds)


def _home_sandbox(name):
    base = Path.home() / f".dsh-lua-{name}-{os.getpid()}"
    if base.exists():
        for path in sorted(base.rglob("*"), reverse=True):
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        base.rmdir()
    base.mkdir()
    return base


def _drop_home_sandbox(base):
    for path in sorted(base.rglob("*"), reverse=True):
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            path.rmdir()
    base.rmdir()


def test_ac_pm_016(tmp_path):
    base = _home_sandbox("pm-016")
    workspace = tmp_path / "workspace"
    first = base / "first"
    second = base / "second"
    other = base / "other"
    workspace.mkdir()
    for path in (first, second, other):
        path.mkdir()
    targets = (first / "one", second / "two", other / "three")

    async def scenario():
        shells = ShellProcesses(workspace, "workspace-write", (first, second))
        try:
            assert (await shells.prepare("workspace-write"))["state"] == "available"
            for index, path in enumerate(targets):
                result = await shells.execute(
                    "owner", f"extra-{index}", f"printf changed > {shlex.quote(str(path))}",
                    "workspace-write", 2000, ignore_output)
                allowed = index < 2
                assert (result["exit_code"] == 0) is allowed
                assert path.exists() is allowed
        finally:
            await shells.aclose()
            _drop_home_sandbox(base)

    asyncio.run(scenario())


def test_ac_pm_017(tmp_path):
    base = _home_sandbox("pm-017")
    workspace = tmp_path / "workspace"
    extra = base / "extra"
    workspace.mkdir()
    extra.mkdir()
    target = extra / "denied"

    async def scenario():
        shells = ShellProcesses(workspace, "read-only", (extra,))
        try:
            assert (await shells.prepare("read-only"))["state"] == "available"
            result = await shells.execute(
                "owner", "extra", f"printf changed > {shlex.quote(str(target))}",
                "read-only", 2000, ignore_output)
            assert result["exit_code"] != 0
            assert not target.exists()
        finally:
            await shells.aclose()
            _drop_home_sandbox(base)

    asyncio.run(scenario())


def test_ac_pm_018(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    missing = tmp_path / "missing"
    plain = tmp_path / "plain"
    plain.write_text("file", encoding="utf-8")
    linked = tmp_path / "linked"
    real = tmp_path / "real"
    real.mkdir()
    linked.symlink_to(real, target_is_directory=True)
    for path in (missing, plain, linked):
        with pytest.raises(ApplicationError, match="invalid_writable_root"):
            Sandbox(workspace, "workspace-write", (path,))


def test_ac_pm_019(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/bwrap")
    root = tmp_path / "workspace"
    extra = tmp_path / "extra"
    root.mkdir()
    extra.mkdir()
    writable = sandbox.launch_profile(
        root.resolve(), "workspace-write", platform="linux",
        extra_writable_dirs=(extra.resolve(),))
    read_only = sandbox.launch_profile(
        root.resolve(), "read-only", platform="linux",
        extra_writable_dirs=(extra.resolve(),))
    writable_binds = [writable.arguments[index:index + 3]
                      for index, item in enumerate(writable.arguments) if item == "--bind"]
    read_only_binds = [read_only.arguments[index:index + 3]
                       for index, item in enumerate(read_only.arguments) if item == "--bind"]
    assert ("--bind", str(extra.resolve()), str(extra.resolve())) in writable_binds
    assert ("--bind", str(extra.resolve()), str(extra.resolve())) not in read_only_binds


def test_ac_cl_045(tmp_path):
    from dsh_lua import ApplicationSpec, open_application
    from dsh_lua.channels.cli import _parser

    extra = tmp_path / "extra"
    extra.mkdir()
    args = _parser().parse_args([
        "run", "--workspace", str(tmp_path),
        "--extra-writable-dir", str(extra),
        "--extra-writable-dir", str(extra),
        "核对额外目录",
    ])
    assert args.extra_writable_dir == [extra, extra]

    async def model(_request):
        yield "不应请求"

    async def scenario():
        with pytest.raises(ApplicationError, match="invalid_writable_root"):
            async with open_application(ApplicationSpec(
                workspace=tmp_path, project_home=tmp_path / "home",
                model_transport=model, permission_mode="workspace-write",
                extra_writable_dirs=(tmp_path / "missing",),
            )):
                pass

    asyncio.run(scenario())
