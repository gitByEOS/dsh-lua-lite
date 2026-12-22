"""加载用户全局与项目指令链，每次请求现读现附。"""

import os
from pathlib import Path
import stat

from dsh_lua.host.user_agents import descriptor_path, home_allow, is_within


INSTRUCTION_LIMIT = 65536
SOURCE_LIMIT = 1024 * 1024
_USER_FILE = "AGENTS.md"
_PROJECT_FILES = ("AGENTS.md", "CLAUDE.md")
_LOCAL_FILES = ("AGENTS.local.md", "CLAUDE.local.md")
_CLOSE = "</system-reminder>"
_ESCAPED_CLOSE = "<\\/system-reminder>"
_INTRO = (
    "以下工作区说明可能与当前工作有关。适用时作为指引。"
    "更具体的说明优先于更宽泛的说明。"
    "它们不覆盖系统说明、开发者说明或用户直接下达的指令。"
)


def render_instructions(files=None):
    loaded = _dedup(_load(_workspace(files)))
    if not loaded:
        return ""
    return _render(loaded)


def _workspace(files):
    if files is None or files.root is None:
        return None
    try:
        return files.directory()
    except OSError:
        return None


def _env_path(name):
    raw = os.environ.get(name, "")
    if type(raw) is not str or not raw.strip() or "\x00" in raw:
        return None
    return Path(raw.strip()).expanduser()


def _display(path, default, default_label, env_label):
    try:
        if path.resolve() == default.resolve():
            return default_label
    except OSError:
        pass
    return env_label


def _homes():
    home = Path.home()
    dsh = _env_path("DSH_HOME") or (home / ".dsh")
    agents = _env_path("DSH_AGENTS_HOME") or (home / ".agents")
    return (
        (dsh, _display(dsh, home / ".dsh", "~/.dsh", "$DSH_HOME")),
        (agents, _display(agents, home / ".agents", "~/.agents", "$DSH_AGENTS_HOME")),
    )


def _open_root(path):
    path = Path(path)
    try:
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    except OSError:
        return None
    finally:
        os.close(parent)


def _open_dir(path):
    try:
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    except OSError:
        return None


def _read_file(dir_fd, name, allow):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > SOURCE_LIMIT or not allow(fd):
            return None
        data = os.read(fd, SOURCE_LIMIT + 1)
    finally:
        os.close(fd)
    if len(data) > SOURCE_LIMIT or b"\0" in data:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return None
    return text if text.strip() else None


def _project_allow(root):
    root = root.resolve()

    def allow(fd):
        try:
            target = descriptor_path(fd)
        except OSError:
            return False
        return is_within(target, root)

    return allow


def _project_root(workspace):
    current = workspace.resolve()
    start = current
    while True:
        try:
            os.stat(current / ".git")
            return current
        except OSError:
            parent = current.parent
            if parent == current:
                return start
            current = parent


def _chain(root, cwd):
    chain = []
    current = cwd.resolve()
    root = root.resolve()
    while current != root:
        chain.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    chain.append(root)
    chain.reverse()
    return chain


def _load(workspace):
    found = []
    for root, display in _homes():
        fd = _open_root(root)
        if fd is None:
            continue
        try:
            text = _read_file(fd, _USER_FILE, home_allow(descriptor_path(fd), workspace))
        finally:
            os.close(fd)
        if text is None:
            continue
        found.append({
            "group": "user-global",
            "chain": "user",
            "display": f"{display}/{_USER_FILE}",
            "content": text,
        })
    if workspace is None:
        return found
    root = _project_root(workspace)
    allow = _project_allow(root)
    for directory in _chain(root, workspace):
        fd = _open_dir(directory)
        if fd is None:
            continue
        try:
            for name in (*_PROJECT_FILES, *_LOCAL_FILES):
                text = _read_file(fd, name, allow)
                if text is None:
                    continue
                found.append({
                    "group": str(directory),
                    "chain": "project",
                    "display": (directory / name).relative_to(root).as_posix(),
                    "content": text,
                })
        finally:
            os.close(fd)
    return found


def _dedup(files):
    seen, kept = {}, []
    for item in files:
        digest = item["content"].strip()
        group = seen.setdefault(item["group"], set())
        if digest in group:
            continue
        group.add(digest)
        kept.append(item)
    return kept


def _escape(text):
    return text.replace(_CLOSE, _ESCAPED_CLOSE)


def _bytes(text):
    return len(text.encode("utf-8"))


def _truncate(text, max_bytes):
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    end = max(0, max_bytes)
    while end > 0 and (data[end] & 0xC0) == 0x80:
        end -= 1
    return data[:end].decode("utf-8")


def _section(item, content=None):
    body = item["content"] if content is None else content
    return f"说明来自：{_escape(item['display'])}\n\n{_escape(body)}"


def _marker(omitted, truncated):
    if not omitted and truncated is None:
        return ""
    parts = []
    if omitted:
        parts.append("省略 " + "、".join(item["display"] for item in omitted))
    if truncated is not None:
        parts.append(
            f"截断 {truncated['display']} 从 {truncated['original']} 到 {truncated['included']} 字节"
        )
    return f"工作区指令预算 {INSTRUCTION_LIMIT} 字节：" + "；".join(parts)


def _join(*blocks):
    return "\n\n".join(block for block in blocks if block)


def _fit_chain(items):
    if not items:
        return ""
    full = _join(*(_section(item) for item in items))
    if _bytes(full) <= INSTRUCTION_LIMIT:
        return full
    for start in range(1, len(items)):
        kept, omitted = items[start:], items[:start]
        text = _join(_marker(omitted, None), *(_section(item) for item in kept))
        if _bytes(text) <= INSTRUCTION_LIMIT:
            return text
    most, omitted = items[-1], items[:-1]
    original = _bytes(most["content"])
    low, high, best = 0, original, ""
    while low <= high:
        mid = (low + high) // 2
        content = _truncate(most["content"], mid)
        truncated = {"display": most["display"], "original": original, "included": _bytes(content)}
        text = _join(_marker(omitted, truncated), _section(most, content))
        if _bytes(text) <= INSTRUCTION_LIMIT:
            best = text
            low = mid + 1
        else:
            high = mid - 1
    if best:
        return best
    marker = _marker(omitted, {"display": most["display"], "original": original, "included": 0})
    return marker if _bytes(marker) <= INSTRUCTION_LIMIT else _truncate(marker, INSTRUCTION_LIMIT)


def _render(files):
    user = _fit_chain([item for item in files if item["chain"] == "user"])
    project = _fit_chain([item for item in files if item["chain"] == "project"])
    text = _join(_INTRO, user, project)
    return text if user or project else ""
