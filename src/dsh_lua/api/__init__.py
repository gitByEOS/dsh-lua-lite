"""应用装配与跨语言数据类型。"""

from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
import base64
from dataclasses import dataclass, field
import hashlib
from pathlib import Path


type Value = None | bool | int | float | str | list[Value] | dict[str, Value]
type HostOperation = Callable[[Value], Awaitable[Value]]
type ModelTransport = Callable[[dict[str, Value]], AsyncGenerator[str | dict[str, Value], None]]

MAX_CONTEXT = 2**63 - 1
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES = 8
MAX_IMAGES_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ImageInput:
    """用户显式交付的内联栅格图片，不是持久附件引用。"""

    data: bytes
    media_type: str = field(init=False)

    def __post_init__(self):
        data = self.data
        if type(data) is not bytes or not 0 < len(data) <= MAX_IMAGE_BYTES:
            raise ApplicationError("invalid_image")
        if data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82"):
            media_type = "image/png"
        elif len(data) >= 4 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
            media_type = "image/jpeg"
        else:
            raise ApplicationError("invalid_image")
        object.__setattr__(self, "media_type", media_type)

    def payload(self) -> dict[str, Value]:
        return {"media_type": self.media_type, "size_bytes": len(self.data),
                "sha256": hashlib.sha256(self.data).hexdigest(), "data": base64.b64encode(self.data).decode("ascii")}


@dataclass(frozen=True, slots=True)
class RunInput:
    """提交新会话或已有会话的一轮输入。"""

    prompt: str
    session_id: str | None = None
    images: tuple[ImageInput, ...] = ()


class ApplicationError(Exception):
    """应用拒绝、Lua 失败或宿主能力异常；代码可供调用方判断。"""

    def __init__(self, code: str, details: Value = None):
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True, slots=True)
class ApplicationSpec:
    """可信调用方提供的 Lua 目录源码和显式声明的宿主能力。"""

    catalog_source: str | None = None
    profile: str = "backend"
    user_overlay: list[dict[str, Value]] | None = None
    caller_overlay: list[dict[str, Value]] | None = None
    host_operations: Mapping[str, HostOperation] = field(default_factory=dict)
    model_transport: ModelTransport | None = None
    workspace: Path | None = None
    project_home: Path | None = None
    permission_mode: str | None = None
    approval_policy: str | None = None
    permission_preset: str | None = None
    extra_writable_dirs: tuple = ()
    max_context: int | None = None
    max_steps: int | None = None
    max_parallel_tool_calls: int = 10
    tool_modules: Mapping[str, str] = field(default_factory=dict)
    max_parallel_model_calls: int = 8
    max_parallel_capability_calls: int | None = None
