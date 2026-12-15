"""读取主目录技能，以及三处规则。技能目录名和最后一级文件可以跟随。"""

import fcntl
import os
from pathlib import Path
import re
import stat


SKILL_LIMIT = 64 * 1024
RULES_LIMIT = 256 * 1024
DESCRIPTION_LIMIT = 500
_TRUE_WORDS = {"true", "yes", "on", "1"}
_SKILL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
_RULE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}\.md\Z")


def agents_root():
    return Path.home() / ".agents"


def _open_root():
    root = agents_root()
    try:
        parent = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        return os.open(root.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    except OSError:
        return None
    finally:
        os.close(parent)


def _open_child(parent, name):
    try:
        return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    except OSError:
        return None


def _open_linked_dir(parent, name):
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=parent)
    except OSError:
        return None


def descriptor_path(fd):
    if hasattr(fcntl, "F_GETPATH"):
        raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        return Path(raw.split(b"\0", 1)[0].decode()).resolve()
    return Path(os.readlink(f"/proc/self/fd/{fd}")).resolve()


def is_within(path, root):
    root = root.resolve()
    return path == root or root in path.parents


def _read_file(dir_fd, name, limit, allow=None):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if allow is not None and not allow(fd):
            return None
        data = os.read(fd, limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit or b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeError:
        return None


def home_allow(home, workspace):
    def allow(fd):
        try:
            target = descriptor_path(fd)
        except OSError:
            return False
        if not is_within(target, home):
            return False
        return workspace is None or not is_within(target, workspace)

    return allow


def read_home_skill(name, workspace=None):
    if _SKILL_NAME.fullmatch(name or "") is None:
        return None
    root = _open_root()
    if root is None:
        return None
    allow = home_allow(descriptor_path(root).parent, workspace)
    try:
        skills = _open_child(root, "skills")
        if skills is None:
            return None
        try:
            folder = _open_linked_dir(skills, name)
            if folder is None:
                return None
            try:
                text = _read_file(folder, "SKILL.md", SKILL_LIMIT, allow)
            finally:
                os.close(folder)
        finally:
            os.close(skills)
    finally:
        os.close(root)
    if text is None:
        return None
    return {"name": name, "path": f"~/.agents/skills/{name}/SKILL.md", "text": text}


def _frontmatter(text):
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    fields = {}
    for line in text[4:end].splitlines():
        if not line or line[0] in " \t#":
            continue
        key, separator, value = line.partition(":")
        if not separator or not key or any(character.isspace() for character in key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        fields[key] = value
    return fields


def _is_true(value):
    return type(value) is str and value.strip().lower() in _TRUE_WORDS


def model_invocation_disabled(text):
    fields = _frontmatter(text or "")
    return fields is not None and _is_true(fields.get("disable-model-invocation"))


_BLOCK_SCALAR = re.compile(r"^[|>][+-]?\d*\Z")


def catalog_description(text):
    fields = _frontmatter(text or "")
    if fields is None or _is_true(fields.get("disable-model-invocation")):
        return None
    description = fields.get("description")
    if type(description) is not str or _BLOCK_SCALAR.fullmatch(description.strip()):
        return None
    normalized = re.sub(r"\s+", " ", description).strip()
    if not normalized:
        return None
    if len(normalized) > DESCRIPTION_LIMIT:
        normalized = normalized[:DESCRIPTION_LIMIT - 3] + "..."
    return normalized.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def summaries_from(dir_fd, allow=None):
    names = sorted(name for name in os.listdir(dir_fd) if _SKILL_NAME.fullmatch(name))
    found = {}
    for name in names:
        folder = _open_linked_dir(dir_fd, name)
        if folder is None:
            continue
        try:
            text = _read_file(folder, "SKILL.md", SKILL_LIMIT, allow)
        finally:
            os.close(folder)
        if text is None:
            continue
        found[name] = catalog_description(text)
    return found


def _rule_body(text):
    """去掉规则文件开头成对的 YAML 头，加载字段不进系统提示。"""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---", 4)
    if end < 0:
        return text
    after = end + 4
    if after < len(text) and text[after] != "\n":
        return text
    if after < len(text):
        after += 1
    if after < len(text) and text[after] == "\n":
        after += 1
    return text[after:]


def blocks_from(dir_fd, allow=None):
    names = sorted(name for name in os.listdir(dir_fd) if _RULE_NAME.fullmatch(name))
    blocks = {}
    for name in names:
        text = _read_file(dir_fd, name, SKILL_LIMIT, allow)
        if not text:
            continue
        body = _rule_body(text)
        if not body.strip():
            continue
        blocks[name] = f"[{name}]\n{body}"
    return blocks


def _join(chosen):
    parts, size = [], 0
    for name in sorted(chosen):
        block = chosen[name]
        encoded = len(block.encode("utf-8"))
        if size + encoded > RULES_LIMIT:
            break
        parts.append(block)
        size += encoded
    return "\n\n".join(parts)


def read_rules(files=None):
    chosen = {}
    workspace = files.directory() if files is not None else None
    if files is not None:
        for name, block in files.rule_blocks():
            chosen.setdefault(name, block)
    root = _open_root()
    if root is None:
        return _join(chosen)
    allow = home_allow(descriptor_path(root).parent, workspace)
    try:
        rules = _open_child(root, "rules")
        if rules is None:
            return _join(chosen)
        try:
            for name, block in blocks_from(rules, allow).items():
                chosen.setdefault(name, block)
        finally:
            os.close(rules)
    finally:
        os.close(root)
    return _join(chosen)


def _home_summaries(workspace):
    root = _open_root()
    if root is None:
        return {}
    allow = home_allow(descriptor_path(root).parent, workspace)
    try:
        skills = _open_child(root, "skills")
        if skills is None:
            return {}
        try:
            return summaries_from(skills, allow)
        finally:
            os.close(skills)
    finally:
        os.close(root)


def skill_catalog(files=None):
    chosen, claimed = {}, set()
    workspace = files.directory() if files is not None else None
    if files is not None:
        entries = files.skill_catalog_entries()
    else:
        entries = ()
    for name, description in (*entries, *_home_summaries(workspace).items()):
        if name in claimed:
            continue
        claimed.add(name)
        if description:
            chosen[name] = description
    if not chosen:
        return ""
    lines = [
        "技能是一组可复用的任务说明。本会话可用的技能如下：",
        "",
        "<available_skills>",
    ]
    lines.extend(f"- `{name}`: {chosen[name]}" for name in sorted(chosen))
    lines.extend([
        "</available_skills>",
        "",
        "用户点名某个技能，或任务明显对上某条描述时，先用 `read_skill` 读取同名技能，再按正文行动。"
        "适用的技能都要读取。目录里只有摘要，未读取前不要推测或执行技能正文。",
    ])
    return "\n".join(lines)
