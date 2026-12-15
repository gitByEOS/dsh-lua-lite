"""读取主目录技能，以及三处规则。每一级都不跟随符号链接。"""

import os
from pathlib import Path
import re
import stat


SKILL_LIMIT = 64 * 1024
RULES_LIMIT = 256 * 1024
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


def _read_file(dir_fd, name, limit):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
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


def read_home_skill(name):
    if _SKILL_NAME.fullmatch(name or "") is None:
        return None
    root = _open_root()
    if root is None:
        return None
    try:
        skills = _open_child(root, "skills")
        if skills is None:
            return None
        try:
            folder = _open_child(skills, name)
            if folder is None:
                return None
            try:
                text = _read_file(folder, "SKILL.md", SKILL_LIMIT)
            finally:
                os.close(folder)
        finally:
            os.close(skills)
    finally:
        os.close(root)
    if text is None:
        return None
    return {"name": name, "path": f"~/.agents/skills/{name}/SKILL.md", "text": text}


def blocks_from(dir_fd):
    names = sorted(name for name in os.listdir(dir_fd) if _RULE_NAME.fullmatch(name))
    blocks = {}
    for name in names:
        text = _read_file(dir_fd, name, SKILL_LIMIT)
        if not text:
            continue
        blocks[name] = f"[{name}]\n{text}"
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
    if files is not None:
        for name, block in files.rule_blocks():
            chosen.setdefault(name, block)
    root = _open_root()
    if root is None:
        return _join(chosen)
    try:
        rules = _open_child(root, "rules")
        if rules is None:
            return _join(chosen)
        try:
            for name, block in blocks_from(rules).items():
                chosen.setdefault(name, block)
        finally:
            os.close(rules)
    finally:
        os.close(root)
    return _join(chosen)
