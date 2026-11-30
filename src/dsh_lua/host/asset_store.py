"""私有路径、耐久发布与内容寻址附件原语。"""

import base64
import binascii
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

from dsh_lua.api import ApplicationError


_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_IMAGE_KEYS = {"data", "sha256", "media_type", "size_bytes"}
_REFERENCE_KEYS = {"attachment", "sha256", "media_type", "size_bytes"}


def identifier(value):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ApplicationError("invalid_request")
    return value


def digest_value(value):
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ApplicationError("invalid_request")
    return value


def private_stat(path, *, is_directory=False):
    metadata = path.lstat()
    is_expected = stat.S_ISDIR(metadata.st_mode) if is_directory else stat.S_ISREG(metadata.st_mode)
    if (not is_expected or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077
            or (not is_directory and metadata.st_nlink != 1)):
        raise ApplicationError("invalid_storage_path")
    return metadata


def sync_file(descriptor):
    os.fsync(descriptor)
    if hasattr(fcntl, "F_FULLFSYNC"):
        fcntl.fcntl(descriptor, fcntl.F_FULLFSYNC)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def ensure_directory(path):
    """逐层创建后同步父目录，不接受受管树中的链接。"""
    try:
        private_stat(path, is_directory=True)
        return path
    except FileNotFoundError:
        pass
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        private_stat(path, is_directory=True)
        return path
    private_stat(path, is_directory=True)
    sync_directory(path)
    sync_directory(path.parent)
    return path


def home_path(home):
    try:
        if isinstance(home, str) and (not home.strip() or "\x00" in home):
            raise ValueError
        candidate = Path(home) if home is not None else Path.home() / ".dsh-lua"
        candidate = candidate.expanduser().absolute()
        # 系统祖先路径可以是平台别名，受管 home 本身不能是链接。
        return candidate.parent.resolve() / candidate.name
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        raise ApplicationError("invalid_project_home") from error


def project_path(home, project_id):
    identifier(project_id)
    try:
        private_stat(home, is_directory=True)
        private_stat(home / "projects", is_directory=True)
        path = home / "projects" / project_id
        private_stat(path, is_directory=True)
        return path
    except FileNotFoundError:
        raise ApplicationError("project_not_found") from None


def open_private(path, flags, *, create=False):
    descriptor = os.open(path, flags | os.O_NOFOLLOW | (os.O_CREAT if create else 0), 0o600)
    try:
        metadata = os.fstat(descriptor)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077 or metadata.st_nlink != 1):
            raise ApplicationError("invalid_storage_path")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _database_identity(metadata, *, is_directory):
    is_expected = stat.S_ISDIR(metadata.st_mode) if is_directory else stat.S_ISREG(metadata.st_mode)
    if (not is_expected or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077
            or (not is_directory and metadata.st_nlink != 1)):
        raise ApplicationError("invalid_storage_path")
    return metadata.st_dev, metadata.st_ino, metadata.st_mode, metadata.st_uid, metadata.st_nlink


@contextmanager
def checked_database_objects(project):
    """钉住目录 fd，并给出打开前的数据库对象。连接实际文件由调用方复核。"""
    directories = []

    def verify():
        for path, descriptor, expected in directories:
            if (expected != _database_identity(path.lstat(), is_directory=True)
                    or expected != _database_identity(os.fstat(descriptor), is_directory=True)):
                raise ApplicationError("invalid_storage_path")

    try:
        for path in (project.parent.parent, project.parent, project):
            descriptor = os.open(path if not directories else path.name,
                                 os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=directories[-1][1] if directories else None)
            directories.append((path, descriptor, None))
            expected = _database_identity(os.fstat(descriptor), is_directory=True)
            directories[-1] = (path, descriptor, expected)
        metadata = os.stat("state.sqlite3", dir_fd=directories[-1][1], follow_symlinks=False)
        database = _database_identity(metadata, is_directory=False)
        verify()
        yield verify, database
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
            raise ApplicationError("invalid_storage_path") from None
        raise
    finally:
        for _, descriptor, _ in reversed(directories):
            os.close(descriptor)


def write_private(path, data):
    descriptor = open_private(path, os.O_WRONLY | os.O_EXCL, create=True)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(data)
            stream.flush()
            sync_file(descriptor)
    finally:
        os.close(descriptor)


class AssetStore:
    """只发布不可变对象；所有引用读取都重新计算长度与摘要。"""

    def __init__(self, project):
        self.project = project

    def _path(self, digest, *, is_create=False):
        digest_value(digest)
        path = self.project
        for name in ("assets", "sha256", digest[:2]):
            path = path / name
            if is_create:
                ensure_directory(path)
            else:
                private_stat(path, is_directory=True)
        return path / digest

    def read(self, digest, size_bytes=None):
        digest_value(digest)
        try:
            path = self._path(digest)
            descriptor = open_private(path, os.O_RDONLY)
            with os.fdopen(descriptor, "rb") as stream:
                if size_bytes is not None and os.fstat(stream.fileno()).st_size != size_bytes:
                    raise ApplicationError("asset_integrity_error", {"digest": digest})
                data = stream.read()
        except FileNotFoundError:
            raise ApplicationError("asset_not_found", {"digest": digest}) from None
        if (size_bytes is not None and len(data) != size_bytes) or hashlib.sha256(data).hexdigest() != digest:
            raise ApplicationError("asset_integrity_error", {"digest": digest})
        return data

    def publish(self, data, digest):
        path = self._path(digest, is_create=True)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ApplicationError("asset_integrity_error", {"digest": digest})
        if path.exists() or path.is_symlink():
            self.read(digest, len(data))
            return
        staging = ensure_directory(self.project / ".staging")
        descriptor, temporary = tempfile.mkstemp(prefix="asset-", dir=staging)
        temporary = Path(temporary)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                sync_file(stream.fileno())
            try:
                os.link(temporary, path, follow_symlinks=False)
            except FileExistsError:
                temporary.unlink()
                self.read(digest, len(data))
                return
            temporary.unlink()
            sync_directory(path.parent)
            sync_directory(staging)
            self.read(digest, len(data))
        finally:
            temporary.unlink(missing_ok=True)

    def externalize(self, value):
        """递归保留数组位置，只转换完整图片对象。"""
        if isinstance(value, list):
            return [self.externalize(item) for item in value]
        if not isinstance(value, dict):
            return value
        if _IMAGE_KEYS <= value.keys():
            self._validate_image(value)
            try:
                data = base64.b64decode(value["data"], validate=True)
            except (ValueError, binascii.Error):
                raise ApplicationError("asset_integrity_error") from None
            if len(data) != value["size_bytes"]:
                raise ApplicationError("asset_integrity_error", {"digest": value["sha256"]})
            self.publish(data, value["sha256"])
            result = {key: self.externalize(item) for key, item in value.items() if key != "data"}
            result["attachment"] = {"digest": value["sha256"]}
            return result
        result = {key: self.externalize(item) for key, item in value.items()}
        if "attachment" in result:
            self.reference(result)
        return result

    @staticmethod
    def _validate_image(value):
        digest_value(value["sha256"])
        if (not isinstance(value.get("data"), str)
                or type(value.get("size_bytes")) is not int or value["size_bytes"] < 0
                or value.get("media_type") not in ("image/png", "image/jpeg")
                or "attachment" in value):
            raise ApplicationError("asset_integrity_error")

    @staticmethod
    def reference(value):
        if not _REFERENCE_KEYS <= value.keys():
            raise ApplicationError("asset_integrity_error")
        attachment = value["attachment"]
        if not isinstance(attachment, dict) or set(attachment) != {"digest"}:
            raise ApplicationError("asset_integrity_error")
        digest = digest_value(attachment["digest"])
        if (value["sha256"] != digest or type(value["size_bytes"]) is not int
                or value["size_bytes"] < 0 or value["media_type"] not in ("image/png", "image/jpeg")):
            raise ApplicationError("asset_integrity_error", {"digest": digest})
        return digest, value["size_bytes"]

    def references(self, value):
        if isinstance(value, list):
            return [reference for item in value for reference in self.references(item)]
        if not isinstance(value, dict):
            return []
        own = [self.reference(value)] if "attachment" in value else []
        return own + [reference for key, item in value.items() if key != "attachment"
                      for reference in self.references(item)]

    def verify(self, value):
        for digest, size_bytes in self.references(value):
            self.read(digest, size_bytes)
        return value


    def hydrate(self, value):
        if isinstance(value, list):
            return [self.hydrate(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "attachment" not in value:
            return {key: self.hydrate(item) for key, item in value.items()}
        digest, size_bytes = self.reference(value)
        data = self.read(digest, size_bytes)
        result = {key: self.hydrate(item) for key, item in value.items() if key != "attachment"}
        result["data"] = base64.b64encode(data).decode("ascii")
        return result
