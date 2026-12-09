"""只读取用户显式指定的有限普通文件。"""

import os
import stat

from dsh_lua.api import ApplicationError, ImageInput, MAX_IMAGE_BYTES, MAX_IMAGES, MAX_IMAGES_BYTES


def _open_image(path, root):
    if root is None:
        return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), []
    from dsh_lua.host.workspace_files import WorkspaceFiles
    return WorkspaceFiles(root)._open(path)


def read_image(path, *, root=None, is_private=False) -> ImageInput:
    parents = []
    try:
        fd, parents = _open_image(path, root)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_IMAGE_BYTES
                    or (is_private and info.st_nlink != 1)):
                raise ApplicationError("invalid_image")
            return ImageInput(stream.read(MAX_IMAGE_BYTES + 1))
    except OSError as error:
        raise ApplicationError("invalid_image") from error
    finally:
        for parent in parents:
            os.close(parent)


def validate_images(images):
    if type(images) is not tuple or any(type(image) is not ImageInput for image in images):
        raise ApplicationError("invalid_image")
    if len(images) > MAX_IMAGES or sum(len(image.data) for image in images) > MAX_IMAGES_BYTES:
        raise ApplicationError("image_budget_exceeded")
    return images


def read_images(paths):
    if len(paths) > MAX_IMAGES:
        raise ApplicationError("image_budget_exceeded")
    return validate_images(tuple(read_image(path) for path in paths))


class ImageBudget:
    def __init__(self, images):
        self.count = len(images)
        self.size = sum(len(image.data) for image in images)

    def include(self, images):
        count = self.count + len(images)
        size = self.size + sum(image["size_bytes"] for image in images)
        if count > MAX_IMAGES or size > MAX_IMAGES_BYTES:
            return False
        self.count, self.size = count, size
        return True
