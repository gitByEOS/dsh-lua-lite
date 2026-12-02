"""装配独立 Lua VM，宿主只交换校验后的值。"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from importlib.resources import files

from lupa.lua54 import LuaError, LuaRuntime

from dsh_lua.api import ApplicationError, ApplicationSpec, Value
from dsh_lua.host.model_http import ModelGatewayError


type InternalOperation = Callable[[str, Value], Awaitable[Value]]


_MODULE_DIRS = ("cordis", "plugins", "bundles", "profiles")


def check_text(value: str) -> None:
    """拒绝 Lua 字符串无法表示的代理码位。"""
    value.encode("utf-8")


class EmbeddedRuntime:
    """每个实例只提供显式注册的异步操作，不把适配器传给 Lua。"""

    def __init__(self, spec: ApplicationSpec):
        self._operations = dict(spec.host_operations)
        for name, operation in self._operations.items():
            if type(name) is not str or not name or not callable(operation):
                raise ApplicationError("invalid_host_operation")
            try:
                check_text(name)
            except UnicodeError as error:
                raise ApplicationError("invalid_host_operation") from error
        source = spec.catalog_source if spec.catalog_source is not None else 'return require("profiles.backend")'
        if type(source) is not str:
            raise ApplicationError("invalid_catalog")
        self._lua = LuaRuntime(register_eval=False, register_builtins=False, unpack_returned_tuples=True)
        resources = files("dsh_lua._lua")
        sources = self._lua.table_from({
            directory + "." + item.name.removesuffix(".lua"): item.read_text(encoding="utf-8")
            for directory in _MODULE_DIRS
            for item in resources.joinpath(directory).iterdir()
            if item.is_file() and item.name.endswith(".lua")
        })
        bridge = resources.joinpath("bridge", "embedded.lua").read_text(encoding="utf-8")
        try:
            check_text(source)
            initialize = self._lua.execute(bridge, name="@bridge.embedded", mode="t")
            self._runtime = initialize(sources, source)
        except (LuaError, UnicodeError) as error:
            raise ApplicationError("invalid_catalog", str(error)) from error

    def _encode(self, value: Value, ancestors: set[int]):
        kind = type(value)
        if value is None:
            return self._runtime.null
        if kind is bool:
            return value
        if kind is int and -(2**63) <= value < 2**63:
            return value
        if kind is float and math.isfinite(value):
            return value
        if kind is str:
            check_text(value)
            return value
        if kind not in (list, dict):
            raise ValueError("仅接受结构化值与有限数值")
        identity = id(value)
        if len(ancestors) == 64 or identity in ancestors:
            raise ValueError("值嵌套过深或包含循环")
        ancestors.add(identity)
        try:
            if kind is list:
                return self._runtime.array(self._lua.table_from([self._encode(item, ancestors) for item in value]))
            return self._lua.table_from({self._encode_key(key): self._encode(item, ancestors) for key, item in value.items()})
        finally:
            ancestors.remove(identity)

    @staticmethod
    def _encode_key(key: str) -> str:
        if type(key) is not str:
            raise ValueError("记录键必须是字符串")
        check_text(key)
        return key

    def encode(self, value: Value):
        """接纳时拍摄数据快照，不借出 Python 对象。"""
        try:
            return self._encode(value, set())
        except ValueError as error:
            raise ApplicationError("invalid_value", str(error)) from error

    @staticmethod
    def _decode(encoded) -> Value:
        tag, payload = encoded[1], encoded[2]
        if tag == "null":
            return None
        if tag == "scalar":
            return payload
        if tag == "array":
            return [EmbeddedRuntime._decode(payload[index]) for index in range(1, len(payload) + 1)]
        if tag == "record":
            return {key: EmbeddedRuntime._decode(value) for key, value in payload.items()}
        raise AssertionError("未知桥接值标签")

    async def _dispatch(self, name: str, encoded, internal: InternalOperation | None):
        is_internal = name.startswith("turn.")
        operation = self._operations.get(name) if not is_internal else internal
        if operation is None:
            return False, self._lua.table(code="host_operation_denied", operation=name)
        try:
            payload = self._decode(encoded)
            result = await (operation(name[5:], payload) if is_internal else operation(payload))
        except (Exception, asyncio.CancelledError) as error:
            code = "background_cancelled" if isinstance(error, asyncio.CancelledError) else "host_operation_failed"
            if name in ("turn.model_open", "turn.model_next") and isinstance(error, ModelGatewayError):
                code = error.code
            if name.startswith("turn.storage_") and isinstance(error, ApplicationError):
                details = {"code": error.code, "operation": name}
                if isinstance(error.details, dict):
                    details.update({key: value for key, value in error.details.items()
                                    if key in ("path", "digest") and isinstance(value, str)})
                return False, self.encode(details)
            if name in ("turn.model_open", "turn.model_next") and isinstance(error, ApplicationError) and error.code == "turn_interrupted":
                code = error.code
            if name.startswith(("turn.shell_", "turn.background_", "turn.job_")):
                if isinstance(error, ApplicationError):
                    code = error.code
                elif isinstance(error, asyncio.CancelledError):
                    code = "background_cancelled"
            return False, self._lua.table(code=code, operation=name)
        try:
            return True, self.encode(result)
        except ApplicationError:
            return False, self._lua.table(code="invalid_host_result", operation=name)

    async def _drive(self, resume, internal: InternalOperation | None = None) -> Value:
        args = ()
        while True:
            try:
                state, *fields = resume(*args)
            except LuaError as error:
                raise ApplicationError("lua_execution_failed", str(error)) from error
            if state == "done":
                return self._decode(fields[0])
            if state == "failed":
                raise ApplicationError(fields[0], self._decode(fields[1]))
            assert state == "host", "未知 Lua 驱动状态"
            args = await self._dispatch(*fields, internal)

    async def permission(self, spec: ApplicationSpec) -> Value:
        """权限配置由同一Lua模型归一化，不在宿主复制预设表。"""
        request = {name: value for name in ("permission_mode", "approval_policy", "permission_preset")
                   if (value := getattr(spec, name)) is not None}
        return await self._drive(self._runtime.permission(self.encode(request)))

    async def open(self, spec: ApplicationSpec) -> Value:
        """校验配置并通过 Cordis 装配必要的应用服务。"""
        request = {"profile": spec.profile}
        for name, overlay in (("user_overlay", spec.user_overlay), ("caller_overlay", spec.caller_overlay)):
            if overlay is not None:
                request[name] = overlay
        return await self._drive(self._runtime.open(self.encode(request)))

    async def invoke(self, operation: str, encoded, internal: InternalOperation | None = None) -> Value:
        """按宿主请求推进一次 Lua 服务调用。"""
        return await self._drive(self._runtime.invoke(operation, encoded), internal)

    async def close(self, internal: InternalOperation | None = None) -> None:
        """推进 Lua 根的卸载直至完成或报告失败。"""
        await self._drive(self._runtime.close(), internal)
