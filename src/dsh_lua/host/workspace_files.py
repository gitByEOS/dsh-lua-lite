"""基于已打开工作区的文件描述符执行有限文本 I/O。"""

import fnmatch
import hashlib
import os
import re
import stat
from uuid import uuid4


LIMIT = 256 * 1024
SKILL_LIMIT = 64 * 1024
SEARCH_CAP = 100
SCAN_CAP = 10_000
_SKILL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SKILL_ROOTS = ((".dsh", "skills"), (".agents", "skills"))
_RULE_ROOTS = ((".dsh", "rules"), (".agents", "rules"))


def failure(code):
    return {"state": "failed", "code": code}


def path_parts(value):
    """工作区内相对路径。拒绝绝对路径、反斜杠、隐藏段和父目录。"""
    if type(value) is not str or not 1 <= len(value) <= 1024 or "\\" in value or value.startswith("/"):
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    parts = value.split("/")
    if not 1 <= len(parts) <= 32:
        return None
    for part in parts:
        if part in ("", ".", "..") or part.startswith(".") or len(os.fsencode(part)) > 255:
            return None
    return parts


def pattern_parts(value):
    """查找模式。允许 * 和 **，仍拒绝绝对路径、隐藏段和父目录。"""
    if type(value) is not str or not 1 <= len(value) <= 256 or "\\" in value or value.startswith("/"):
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    parts = value.split("/")
    if not 1 <= len(parts) <= 32:
        return None
    for part in parts:
        if part in ("", ".", "..") or part.startswith(".") or len(os.fsencode(part)) > 255:
            return None
    return parts


def glob_matches(path, pattern):
    """按 globstar 匹配相对路径。不含斜杠的模式匹配任意深度的文件名。"""
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
    return _glob_parts(path.split("/"), pattern.split("/"))


def _glob_parts(names, patterns):
    if not patterns:
        return not names
    head, rest = patterns[0], patterns[1:]
    if head == "**":
        return _glob_parts(names, rest) or (bool(names) and _glob_parts(names[1:], patterns))
    return bool(names) and fnmatch.fnmatchcase(names[0], head) and _glob_parts(names[1:], rest)


class FileError(Exception):
    pass


class WorkspaceFiles:
    def __init__(self, root):
        self.root = root

    def _open(self, name):
        parts = path_parts(name)
        if parts is None:
            raise FileError("invalid_tool_arguments")
        directory, parents = self.root, []
        try:
            for part in parts[:-1]:
                fd = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=directory)
                parents.append(fd)
                directory = fd
            return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory), parents
        except OSError:
            for fd in parents:
                os.close(fd)
            raise

    def _snapshot(self, name):
        fd, parents = self._open(name)
        try:
            return self._read_fd(fd)
        finally:
            for parent in parents:
                os.close(parent)

    def _read_fd(self, fd):
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise FileError("file_not_allowed")
            content = stream.read(LIMIT + 1)
            after = os.fstat(stream.fileno())
        if len(content) > LIMIT:
            raise FileError("file_too_large")
        if (before.st_mtime_ns, before.st_ctime_ns, before.st_size) != (after.st_mtime_ns, after.st_ctime_ns, after.st_size):
            raise FileError("file_changed")
        return content, after

    def identity(self, name):
        fd, parents = self._open(name)
        try:
            info = os.fstat(fd)
            os.close(fd)
            return info.st_dev, info.st_ino
        finally:
            for parent in parents:
                os.close(parent)

    def read(self, arguments):
        if set(arguments) != {"name"} or path_parts(arguments["name"]) is None:
            raise FileError("invalid_tool_arguments")
        content, _ = self._snapshot(arguments["name"])
        return {"text": content.decode("utf-8"), "sha256": hashlib.sha256(content).hexdigest()}

    def publish(self, arguments, *, identity=None):
        fields = {"name", "text"} if identity is None else {"name", "text", "expected_sha256"}
        parts = path_parts(arguments["name"])
        if set(arguments) != fields or parts is None or type(arguments["text"]) is not str:
            raise FileError("invalid_tool_arguments")
        content = arguments["text"].encode("utf-8")
        if len(content) > LIMIT:
            raise FileError("file_too_large")
        directory, parents = self.root, []
        try:
            for part in parts[:-1]:
                opened = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=directory)
                parents.append(opened)
                directory = opened
        except OSError:
            for opened in parents:
                os.close(opened)
            raise
        leaf, temporary = parts[-1], f".dsh-{uuid4().hex}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                if identity is not None:
                    current, info = self._snapshot(arguments["name"])
                    if identity != (info.st_dev, info.st_ino) or hashlib.sha256(current).hexdigest() != arguments["expected_sha256"]:
                        raise FileError("file_changed")
                    os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            if identity is None:
                os.link(temporary, leaf, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            else:
                # 原子发布不是跨进程 CAS；外部不合作写者仍需项目写锁。
                os.replace(temporary, leaf, src_dir_fd=directory, dst_dir_fd=directory)
                temporary = None
        finally:
            if temporary is not None:
                os.unlink(temporary, dir_fd=directory)
            for opened in parents:
                os.close(opened)
        value = {"name": arguments["name"]}
        if identity is not None:
            value["sha256"] = hashlib.sha256(content).hexdigest()
        return value

    def _files(self, directory, prefix, found):
        if len(found) >= SCAN_CAP:
            return True
        try:
            names = sorted(name for name in os.listdir(directory) if not name.startswith("."))
        except OSError:
            return False
        truncated = False
        for name in names:
            if len(prefix) >= 32 or len(found) >= SCAN_CAP:
                return True
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
            except OSError:
                continue
            try:
                info = os.fstat(fd)
                rel = prefix + [name]
                if stat.S_ISREG(info.st_mode):
                    found.append("/".join(rel))
                elif stat.S_ISDIR(info.st_mode):
                    truncated = self._files(fd, rel, found) or truncated
            finally:
                os.close(fd)
        return truncated or len(found) >= SCAN_CAP

    def _list(self, parts):
        parents = []
        directory = self.root
        try:
            for index, part in enumerate(parts):
                opened = os.open(part, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
                parents.append(opened)
                info = os.fstat(opened)
                if stat.S_ISREG(info.st_mode) and index == len(parts) - 1:
                    return ["/".join(parts)], False
                if not stat.S_ISDIR(info.st_mode):
                    raise OSError
                directory = opened
            found = []
            truncated = self._files(directory, list(parts), found)
            return found, truncated
        finally:
            for opened in parents:
                os.close(opened)

    def _search_root(self, arguments):
        if set(arguments) - {"pattern", "path"} or type(arguments.get("pattern")) is not str:
            raise FileError("invalid_tool_arguments")
        raw = arguments.get("path", "")
        if raw == "" or raw == ".":
            return []
        if type(raw) is str and raw.startswith("./"):
            raw = raw[2:]
            if raw == "" or raw == ".":
                return []
        parts = path_parts(raw)
        if parts is None:
            raise FileError("invalid_tool_arguments")
        return parts

    def glob(self, arguments):
        parts = self._search_root(arguments)
        if pattern_parts(arguments["pattern"]) is None:
            raise FileError("invalid_tool_arguments")
        found, scanned = self._list(parts)
        prefix = "/".join(parts) + "/" if parts else ""
        matched = []
        for path in found:
            relative = path[len(prefix):] if prefix else path
            if glob_matches(relative, arguments["pattern"]):
                matched.append(path)
        matched.sort()
        return {"paths": matched[:SEARCH_CAP], "truncated": scanned or len(matched) > SEARCH_CAP}

    def grep(self, arguments):
        parts = self._search_root(arguments)
        pattern = arguments["pattern"]
        if not 1 <= len(pattern) <= 128 or "\n" in pattern:
            raise FileError("invalid_tool_arguments")
        try:
            compiled = re.compile(pattern)
        except re.error as error:
            raise FileError("invalid_tool_arguments") from error
        found, scanned = self._list(parts)
        matches = []
        overflow = scanned
        for path in found:
            if len(matches) >= SEARCH_CAP:
                overflow = True
                break
            try:
                fd, parents = self._open(path)
            except (OSError, FileError):
                continue
            try:
                with os.fdopen(fd, "rb") as stream:
                    data = stream.read(LIMIT + 1)
            finally:
                for parent in parents:
                    os.close(parent)
            if len(data) > LIMIT or b"\0" in data:
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeError:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if compiled.search(line) is None:
                    continue
                matches.append({"path": path, "line": number, "text": line[:500]})
                if len(matches) >= SEARCH_CAP:
                    overflow = True
                    break
        return {"matches": matches, "truncated": overflow}

    def _open_directory(self, parts):
        directory, parents = self.root, []
        try:
            for part in parts:
                fd = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=directory)
                parents.append(fd)
                directory = fd
            return parents.pop(), parents
        except OSError:
            for fd in parents:
                os.close(fd)
            raise

    def rule_blocks(self):
        if self.root is None:
            return
        from dsh_lua.host.user_agents import blocks_from, descriptor_path, is_within
        workspace = self.directory()

        def allow(fd):
            try:
                return is_within(descriptor_path(fd), workspace)
            except OSError:
                return False

        for base in _RULE_ROOTS:
            try:
                directory, parents = self._open_directory(base)
            except OSError:
                continue
            try:
                yield from blocks_from(directory, allow).items()
            finally:
                os.close(directory)
                for fd in parents:
                    os.close(fd)

    def _open_exact(self, parts):
        directory, parents = self.root, []
        try:
            for part in parts[:-1]:
                fd = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=directory)
                parents.append(fd)
                directory = fd
            return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory), parents
        except OSError:
            for fd in parents:
                os.close(fd)
            raise

    def directory(self):
        from dsh_lua.host.user_agents import descriptor_path
        return descriptor_path(self.root)

    def _open_skill_dir(self, parts):
        directory, parents = self.root, []
        try:
            for index, part in enumerate(parts):
                flags = os.O_RDONLY | os.O_DIRECTORY
                if index != len(parts) - 1:
                    flags |= os.O_NOFOLLOW
                fd = os.open(part, flags, dir_fd=directory)
                parents.append(fd)
                directory = fd
            return parents.pop(), parents
        except OSError:
            for fd in parents:
                os.close(fd)
            raise

    def _read_skill_file(self, parts):
        from dsh_lua.host.user_agents import descriptor_path, is_within
        try:
            directory, parents = self._open_skill_dir(parts[:-1])
        except OSError:
            return None
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK, dir_fd=directory)
        except OSError:
            os.close(directory)
            for parent in parents:
                os.close(parent)
            return None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not is_within(descriptor_path(fd), self.directory()):
                return None
            data = os.read(fd, SKILL_LIMIT + 1)
        finally:
            os.close(fd)
            os.close(directory)
            for parent in parents:
                os.close(parent)
        if len(data) > SKILL_LIMIT or b"\0" in data:
            raise FileError("file_not_available")
        try:
            return data.decode("utf-8")
        except UnicodeError:
            raise FileError("file_not_available") from None

    def skill_catalog_entries(self):
        from dsh_lua.host.user_agents import descriptor_path, is_within, summaries_from
        if self.root is None:
            return
        workspace = self.directory()

        def allow(fd):
            try:
                return is_within(descriptor_path(fd), workspace)
            except OSError:
                return False

        for base in _SKILL_ROOTS:
            try:
                directory, parents = self._open_directory(base)
            except OSError:
                continue
            try:
                yield from summaries_from(directory, allow).items()
            finally:
                os.close(directory)
                for fd in parents:
                    os.close(fd)

    def read_skill(self, arguments):
        name = arguments.get("name") if type(arguments) is dict and set(arguments) == {"name"} else None
        if _SKILL_NAME.fullmatch(name or "") is None:
            raise FileError("invalid_tool_arguments")
        from dsh_lua.host.user_agents import model_invocation_disabled, read_home_skill
        for base in _SKILL_ROOTS:
            text = self._read_skill_file((*base, name, "SKILL.md"))
            if text is None:
                continue
            if model_invocation_disabled(text):
                raise FileError("skill_not_model_invocable")
            return {"name": name, "path": "/".join((*base, name, "SKILL.md")), "text": text}
        home = read_home_skill(name, self.directory() if self.root is not None else None)
        if home is not None:
            if model_invocation_disabled(home["text"]):
                raise FileError("skill_not_model_invocable")
            return home
        raise FileError("file_not_available")

    def execute(self, operation, arguments, *, identity=None):
        try:
            if operation == "read_skill":
                value = self.read_skill(arguments)
            elif operation == "read_file":
                value = self.read(arguments)
            elif operation == "glob":
                value = self.glob(arguments)
            elif operation == "grep":
                value = self.grep(arguments)
            else:
                value = self.publish(arguments, identity=identity)
            return {"state": "succeeded", "value": value}
        except FileError as error:
            return failure(str(error))
        except FileExistsError:
            return failure("file_exists")
        except (OSError, UnicodeError):
            return failure("file_not_available")
