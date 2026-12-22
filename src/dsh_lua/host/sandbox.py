"""固定执行档与系统文件效果沙箱；不解释审批或预设。"""

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import signal
import stat
import sys
import tempfile

from dsh_lua.api import ApplicationError


MODES = ("read-only", "workspace-write", "danger-full-access")
BASH = "/bin/bash"
CLOSE_TIMEOUT = 5
SEATBELT = '(version 1)(allow default)(deny file-write*)(allow file-write* (literal "/dev/null"))'


def clean_environment():
    """仅继承定位基础程序、主目录与本地化所需的环境，不继承加载器钩子。"""
    allowed = {"PATH", "HOME", "LANG", "LANGUAGE", "TZ"}
    environment = {name: value for name, value in os.environ.items()
                   if (name in allowed or name.startswith("LC_")) and not value.startswith("() {")}
    environment.setdefault("PATH", os.defpath)
    return environment


def validate_mode(mode):
    if type(mode) is not str or mode not in MODES:
        raise ApplicationError("invalid_permission_mode")


@dataclass(frozen=True, slots=True)
class LaunchProfile:
    root: Path
    mode: str
    backend: str
    arguments: tuple[str, ...]


def _plain_directory(path):
    current = Path(path.anchor)
    try:
        parts = path.parts[1:]
    except (OSError, ValueError):
        return None
    for part in parts:
        if part in ("", ".", ".."):
            return None
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return None
    return current


def temp_directories():
    """可写档额外允许的临时目录。`/tmp` 与每用户临时目录解析后相同则只留一处。"""
    found = []
    for raw in ("/tmp", tempfile.gettempdir()):
        try:
            located = Path(raw).resolve()
        except OSError:
            continue
        if not located.is_dir() or located in found:
            continue
        if any(character in str(located) for character in '"\n\\'):
            continue
        found.append(located)
    return found


def git_directory(root):
    """链接工作区的 Git 目录在工作区外面。只授权这一处，不跟随符号链接。"""
    marker = root / ".git"
    try:
        info = marker.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return None
    try:
        text = marker.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    line = text.strip()
    if not line.startswith("gitdir: "):
        return None
    raw = line[len("gitdir: "):]
    if not raw or "\n" in raw or "\x00" in raw:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    located = _plain_directory(candidate)
    if located is None or located.parent.name != "worktrees" or located.parent.parent.name != ".git":
        return None
    grant = located.parent.parent
    if _plain_directory(grant) != grant:
        return None
    try:
        grant.relative_to(root)
        return None
    except ValueError:
        return grant


def _unsafe_path(path):
    text = str(path)
    return "\x00" in text or any(character in text for character in '"\n\\')


def extra_directory(path):
    """额外可写目录必须是已存在的物理绝对目录，不跟随符号链接。"""
    try:
        candidate = Path(path).expanduser()
    except (TypeError, ValueError, RuntimeError) as error:
        raise ApplicationError("invalid_writable_root") from error
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if _unsafe_path(candidate):
        raise ApplicationError("invalid_writable_root")
    located = _plain_directory(candidate)
    if located is None:
        raise ApplicationError("invalid_writable_root")
    return located


def freeze_extra_writable_dirs(roots):
    """把额外目录收成去重后的物理路径元组。"""
    if roots is None:
        return ()
    if isinstance(roots, (str, bytes, Path)) or not isinstance(roots, (list, tuple)):
        raise ApplicationError("invalid_writable_root")
    found = []
    for item in roots:
        located = extra_directory(item)
        if located not in found:
            found.append(located)
    return tuple(found)


def launch_profile(root, mode, *, platform=None, extra_writable_dirs=()):
    validate_mode(mode)
    platform = sys.platform if platform is None else platform
    if mode == "danger-full-access":
        return LaunchProfile(root, mode, "bash", (BASH, "--noprofile", "--norc"))
    extras = freeze_extra_writable_dirs(extra_writable_dirs) if mode == "workspace-write" else ()
    extras = tuple(path for path in extras if path != root)
    gitdir = git_directory(root) if mode == "workspace-write" else None
    if gitdir is not None and any(character in str(gitdir) for character in '"\n\\'):
        gitdir = None
    if platform == "darwin":
        policy = SEATBELT
        defines = ["WORKSPACE=" + str(root)]
        if mode == "workspace-write":
            policy += '(allow file-write* (subpath (param "WORKSPACE")))'
            for index, path in enumerate(temp_directories()):
                name = f"TEMP{index}"
                policy += f'(allow file-write* (subpath (param "{name}")))'
                defines.append(name + "=" + str(path))
            for index, path in enumerate(extras):
                name = f"EXTRA{index}"
                policy += f'(allow file-write* (subpath (param "{name}")))'
                defines.append(name + "=" + str(path))
        if gitdir is not None:
            policy += '(allow file-write* (subpath (param "GITDIR")))'
            defines.append("GITDIR=" + str(gitdir))
        arguments = ("/usr/bin/sandbox-exec", *(item for define in defines for item in ("-D", define)),
                     "-p", policy, BASH, "--noprofile", "--norc")
        return LaunchProfile(root, mode, "seatbelt", arguments)
    if platform == "linux":
        runner = shutil.which("bwrap")
        if runner is None:
            raise ApplicationError("sandbox_unavailable")
        arguments = (runner, "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/",
                     "--proc", "/proc", "--remount-ro", "/proc", "--tmpfs", "/dev",
                     "--dev-bind", "/dev/null", "/dev/null", "--remount-ro", "/dev")
        if mode == "workspace-write":
            arguments += ("--tmpfs", "/tmp", "--bind", str(root), str(root))
            for path in extras:
                arguments += ("--bind", str(path), str(path))
        if gitdir is not None:
            arguments += ("--bind", str(gitdir), str(gitdir))
        arguments += ("--chdir", str(root), "--", BASH, "--noprofile", "--norc")
        return LaunchProfile(root, mode, "bubblewrap", arguments)
    raise ApplicationError("sandbox_unavailable")


async def finish_cleanup(task):
    """重复取消不能让资源回收半途脱离调用者。"""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


async def stop_process_group(process):
    """只承诺普通进程组；主动 setsid 脱离的守护进程不在覆盖范围。"""
    deadline = asyncio.get_running_loop().time() + CLOSE_TIMEOUT
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        except OSError as error:
            raise ApplicationError("shell_cleanup_failed") from error
        if sig == signal.SIGTERM:
            await asyncio.sleep(0.05)
    waiter = asyncio.create_task(process.wait())
    remaining = max(0, deadline - asyncio.get_running_loop().time())
    done, _ = await asyncio.wait({waiter}, timeout=remaining)
    if not done:
        waiter.cancel()
        raise ApplicationError("shell_cleanup_failed")
    while True:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            # 内核可能短暂拒绝查询刚被回收的组，仍须等到确认不存在。
            pass
        if asyncio.get_running_loop().time() >= deadline:
            raise ApplicationError("shell_cleanup_failed")
        await asyncio.sleep(0.01)


class Sandbox:
    def __init__(self, workspace, permission_mode, extra_writable_dirs=()):
        validate_mode(permission_mode)
        self.permission_mode = permission_mode
        self.extra_writable_dirs = freeze_extra_writable_dirs(extra_writable_dirs)
        self.root = None
        if workspace is not None:
            try:
                self.root = Path(workspace).resolve(strict=True)
                if not self.root.is_dir():
                    raise OSError("工作区不是目录")
            except (OSError, TypeError, ValueError) as error:
                raise ApplicationError("invalid_workspace") from error
        self._profiles = {}
        self._probe_lock = asyncio.Lock()

    async def prepare(self, mode):
        validate_mode(mode)
        if MODES.index(mode) > MODES.index(self.permission_mode):
            raise ApplicationError("permission_denied")
        if self.root is None:
            raise ApplicationError("shell_workspace_required")
        async with self._probe_lock:
            if mode not in self._profiles:
                profile = launch_profile(
                    self.root, mode, extra_writable_dirs=self.extra_writable_dirs)
                await self._probe(profile)
                self._profiles[mode] = profile
            return self._profiles[mode]

    async def _probe(self, profile):
        """探测只执行固定空命令，不接收任何用户命令。"""
        process = None
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(
            *profile.arguments, "-c", ":", cwd=profile.root, env=clean_environment(),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, close_fds=True, start_new_session=True))
        try:
            process = await asyncio.shield(spawning)
            async with asyncio.timeout(CLOSE_TIMEOUT):
                code = await process.wait()
            if code != 0:
                raise ApplicationError("sandbox_unavailable")
        except asyncio.CancelledError:
            process = await finish_cleanup(spawning)
            await finish_cleanup(asyncio.create_task(stop_process_group(process)))
            raise
        except (OSError, TimeoutError) as error:
            if process is not None:
                await stop_process_group(process)
            raise ApplicationError("sandbox_unavailable") from error
