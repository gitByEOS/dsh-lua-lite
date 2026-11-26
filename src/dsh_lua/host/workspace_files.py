"""基于已打开工作区的文件描述符执行有限文本 I/O。"""

import hashlib
import os
import re
import stat
from uuid import uuid4


LIMIT = 256 * 1024


def failure(code):
    return {"state": "failed", "code": code}


def basename(value):
    return (type(value) is str and not value.startswith(".")
            and re.fullmatch(r"[^/\\\x00-\x1f\x7f]{1,255}", value) is not None
            and len(os.fsencode(value)) <= 255)


class FileError(Exception):
    pass


class WorkspaceFiles:
    def __init__(self, root):
        self.root = root

    def _snapshot(self, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.root)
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
        info = os.stat(name, dir_fd=self.root, follow_symlinks=False)
        return info.st_dev, info.st_ino

    def read(self, arguments):
        if set(arguments) != {"name"} or not basename(arguments["name"]):
            raise FileError("invalid_tool_arguments")
        content, _ = self._snapshot(arguments["name"])
        return {"text": content.decode("utf-8"), "sha256": hashlib.sha256(content).hexdigest()}

    def publish(self, arguments, *, identity=None):
        fields = {"name", "text"} if identity is None else {"name", "text", "expected_sha256"}
        if set(arguments) != fields or not basename(arguments["name"]) or type(arguments["text"]) is not str:
            raise FileError("invalid_tool_arguments")
        name, content = arguments["name"], arguments["text"].encode("utf-8")
        if len(content) > LIMIT:
            raise FileError("file_too_large")
        temporary = f".dsh-{uuid4().hex}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                if identity is not None:
                    current, info = self._snapshot(name)
                    if identity != (info.st_dev, info.st_ino) or hashlib.sha256(current).hexdigest() != arguments["expected_sha256"]:
                        raise FileError("file_changed")
                    os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            if identity is None:
                os.link(temporary, name, src_dir_fd=self.root, dst_dir_fd=self.root, follow_symlinks=False)
            else:
                # 原子发布不是跨进程 CAS；外部不合作写者仍需项目写锁。
                os.replace(temporary, name, src_dir_fd=self.root, dst_dir_fd=self.root)
                temporary = None
        finally:
            if temporary is not None:
                os.unlink(temporary, dir_fd=self.root)
        value = {"name": name}
        if identity is not None:
            value["sha256"] = hashlib.sha256(content).hexdigest()
        return value

    def execute(self, operation, arguments, *, identity=None):
        try:
            if operation == "read_file":
                value = self.read(arguments)
            else:
                value = self.publish(arguments, identity=identity)
            return {"state": "succeeded", "value": value}
        except FileError as error:
            return failure(str(error))
        except FileExistsError:
            return failure("file_exists")
        except (OSError, UnicodeError):
            return failure("file_not_available")
