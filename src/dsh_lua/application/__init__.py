"""应用拥有在途驱动；关闭先停接纳，再排空和卸载。"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from dsh_lua.api import MAX_CONTEXT, ApplicationError, ApplicationSpec, RunInput, Value
from dsh_lua.application.turn import TurnDriver, TurnHandle
from dsh_lua.application.tree import TreeTasks
from dsh_lua.application.background import BackgroundTasks
from dsh_lua.application.trace import sample_clock
from dsh_lua.bootstrap import EmbeddedRuntime, check_text
from dsh_lua.host.image_input import ImageBudget, validate_images
from dsh_lua.host.tool_process import ToolProcesses
from dsh_lua.host.sandbox import MODES, freeze_extra_writable_dirs
from dsh_lua.host.shell_process import ShellProcesses
from dsh_lua.host.project_store import ProjectStore


_drivers: ContextVar[tuple[Application, ...]] = ContextVar("dsh_lua_drivers", default=())


async def _settle[T](task: asyncio.Task[T]) -> T:
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancellation = error
        except Exception:
            break
    try:
        result = task.result()
    except Exception as error:
        if cancellation:
            raise BaseExceptionGroup("等待者取消且应用操作失败", [cancellation, error]) from None
        raise
    if cancellation:
        raise cancellation
    return result


class Application:
    """由 open_application 交付，同一实例只在其打开的事件循环使用。"""

    def __init__(self, runtime: EmbeddedRuntime, spec: ApplicationSpec, tools: ToolProcesses):
        self._runtime: EmbeddedRuntime | None = runtime
        self._loop = asyncio.get_running_loop()
        self._invocations: set[asyncio.Task[Value]] = set()
        self._turns: dict[str, TurnDriver] = {}
        self._transport = spec.model_transport
        self._max_context = spec.max_context
        self._max_steps = spec.max_steps
        self._tools = tools
        self._store = ProjectStore(spec.project_home, spec.workspace)
        self._storage_failure = None
        self._storage_generation = 0
        self._storage_changed = asyncio.Event()
        self._permission_mode = spec.permission_mode
        self._approval_policy = spec.approval_policy
        self._background = BackgroundTasks()
        self._shells = ShellProcesses(
            spec.workspace, spec.permission_mode, spec.extra_writable_dirs)
        self._resource_changes = {}
        self._model_slots = asyncio.Semaphore(spec.max_parallel_model_calls)
        self._trees = TreeTasks()
        self._agents = {}
        self._children = {}
        self._native_calls = {}
        self._stopped_agents = set()
        self._agent_changes = {}
        self._pending_wakes: set[str] = set()
        self._is_turn_backend = False
        self._closing: asyncio.Task[None] | None = None

    def _check_access(self):
        if asyncio.get_running_loop() is not self._loop:
            raise ApplicationError("application_wrong_loop")
        if self in _drivers.get():
            raise ApplicationError("application_reentrant")

    async def _drive[T](self, operation: Coroutine[None, None, T]) -> T:
        token = _drivers.set((*_drivers.get(), self))
        try:
            return await operation
        finally:
            _drivers.reset(token)

    async def invoke(self, operation: str, payload: Value) -> Value:
        """调用已装配的 Lua 应用服务；取消等待不会遗弃 Lua 协程。"""
        self._check_access()
        if self._closing is not None:
            raise ApplicationError("application_closed")
        if type(operation) is not str or not operation:
            raise ApplicationError("invalid_application_operation")
        try:
            check_text(operation)
        except UnicodeError as error:
            raise ApplicationError("invalid_application_operation") from error
        runtime = self._runtime
        assert runtime is not None
        encoded = runtime.encode(payload)
        task = asyncio.create_task(self._drive(runtime.invoke(operation, encoded, self._control_host)))
        self._invocations.add(task)
        try:
            if operation == "job_output":
                return await asyncio.shield(task)
            return await _settle(task)
        except asyncio.CancelledError:
            if operation == "job_output":
                task.cancel()
                try:
                    await _settle(task)
                except ApplicationError as error:
                    if error.code != "background_cancelled":
                        raise
            raise
        finally:
            self._invocations.remove(task)

    def _check_turn_backend(self) -> EmbeddedRuntime:
        self._check_access()
        if self._closing is not None:
            raise ApplicationError("application_closed")
        if not self._is_turn_backend:
            raise ApplicationError("turn_backend_missing")
        if self._storage_failure is not None:
            raise self._storage_failure
        assert self._runtime is not None
        return self._runtime

    def _track(self, operation: Coroutine[None, None, Value]) -> asyncio.Task[Value]:
        task = asyncio.create_task(self._drive(operation))
        self._invocations.add(task)
        task.add_done_callback(self._invocations.discard)
        return task

    def set_permission_mode(self, mode):
        """下一轮和随后的工具、Shell 使用这个档。已经在跑的轮次保持原档。"""
        self._check_access()
        if mode not in MODES:
            raise ApplicationError("invalid_permission_mode")
        self._permission_mode = mode
        self._tools.permission_mode = mode
        self._shells.sandbox.permission_mode = mode
        return mode

    async def start_turn(self, request: RunInput) -> TurnHandle:
        """仅等待 Lua 接纳；接纳后的运行由应用持有。"""
        runtime = self._check_turn_backend()
        if type(request) is not RunInput:
            raise ApplicationError("invalid_turn_input")
        known = self._agents.get(request.session_id) if type(request.session_id) is str else None
        if known is not None and known["identity"].get("depth", 0) > 0:
            raise ApplicationError("subagent_not_resumable")
        payload = {"prompt": request.prompt, "session_id": request.session_id}
        images = validate_images(request.images)
        if images:
            payload["images"] = [image.payload() for image in images]
        if self._max_context is not None:
            payload["max_context"] = self._max_context
        if self._max_steps is not None:
            payload["max_steps"] = self._max_steps
        session_id = request.session_id or uuid4().hex
        identity = {"session_id": session_id, "turn_id": uuid4().hex,
                    "root_session_id": session_id, "depth": 0}
        identity["root_turn_id"] = identity["turn_id"]
        driver, task = self._launch("start_turn", payload, identity, ImageBudget(images), self._permission_mode)
        await asyncio.wait((task, driver.accepted), return_when=asyncio.FIRST_COMPLETED)
        if not driver.accepted.done():
            task.result()
            raise ApplicationError("turn_admission_missing")
        return TurnHandle(driver, task)

    def _publish(self, driver, frame):
        root = driver.identity["root_session_id"]
        if frame["kind"] == "accepted":
            previous = self._agents.get(frame["session_id"], {})
            self._agents[frame["session_id"]] = {"identity": dict(driver.identity),
                "permission_mode": driver.permission_mode,
                "permission_ceiling": previous.get("permission_ceiling", previous.get("permission_mode", driver.permission_mode))}
        self._trees.publish(root, frame)

    def _launch(self, operation, payload, identity, images, permission_mode):
        runtime = self._runtime
        assert runtime is not None
        driver = TurnDriver(self._transport, self._tools, images, identity=identity,
                            model_slots=self._model_slots, internal=self._driver_host,
                            publish=self._publish, permission_mode=permission_mode)
        turn_id = identity["turn_id"]
        driver.allow_capability = lambda operation: identity["session_id"] not in self._stopped_agents
        self._turns[turn_id] = driver
        async def run():
            try:
                result = await driver.run(runtime.invoke(operation, runtime.encode(payload), driver.dispatch))
            except ApplicationError as error:
                if identity.get("run_id") is not None:
                    failed = {"state": "failed", "code": error.code, "session_id": identity["session_id"],
                              "turn_id": identity["turn_id"]}
                    await runtime.invoke("complete_child", runtime.encode({"run_id": identity["run_id"], "result": failed}), driver.dispatch)
                raise
            if identity.get("run_id") is not None:
                await runtime.invoke("complete_child", runtime.encode({"run_id": identity["run_id"], "result": result}), driver.dispatch)
            return result

        task = self._track(run())
        driver.task = task
        self._trees.track(task, identity["root_session_id"])

        def release(completed):
            self._turns.pop(turn_id, None)
            driver.changed.set()
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(release)
        return driver, task

    def _turn_options(self, prompt, session_id=None, delegation=None):
        payload = {"prompt": prompt, "session_id": session_id}
        if self._max_context is not None:
            payload["max_context"] = self._max_context
        if self._max_steps is not None:
            payload["max_steps"] = self._max_steps
        if isinstance(delegation, dict):
            for key in ("provider", "model", "reasoning_effort"):
                if key in delegation:
                    payload[key] = delegation[key]
        return payload

    async def _driver_host(self, driver, operation, payload):
        runtime = self._runtime
        assert runtime is not None
        if operation == "permission_options":
            return {"permission_mode": driver.permission_mode, "approval_policy": self._approval_policy}
        if operation.startswith("shell_"):
            return await self._resource_host(operation, payload, driver)
        if operation == "job_wait":
            waiting = asyncio.create_task(self._resource_signal(operation, payload))
            driver.interruptible.add(waiting)
            if driver.is_interrupted:
                waiting.cancel()
            try:
                return await waiting
            finally:
                driver.interruptible.discard(waiting)
        if operation == "execute_tool":
            task = asyncio.current_task()
            source = driver.identity["session_id"], driver.identity["turn_id"], payload["id"]
            self._native_calls[task] = source
            try:
                invocation = asyncio.create_task(runtime.invoke("execute_tool", runtime.encode(payload), driver.dispatch))
                try:
                    return await asyncio.shield(invocation)
                except asyncio.CancelledError:
                    # 工具取消先通知所属轮次，再排空Lua等待，避免遗留原生协程。
                    cancelled = asyncio.create_task(runtime.invoke("cancel_turn", runtime.encode({
                        "session_id": driver.identity["session_id"], "turn_id": driver.identity["turn_id"],
                    }), self._control_host))
                    try:
                        await _settle(cancelled)
                    finally:
                        await _settle(invocation)
                    raise
            finally:
                self._native_calls.pop(task, None)
        if operation == "native_settled":
            key = driver.identity["turn_id"], payload["call_id"]
            entry = self._children.get(key)
            if entry is not None:
                entry["settled"].set()
            return None
        if operation == "child_identity":
            return self._child_identity(driver, payload)
        if operation == "child_start":
            return self._child_start(driver, payload)
        if operation == "agent_wake":
            return self._agent_wake(payload, driver.identity["root_session_id"])
        return await self._control_host(operation, payload)

    def _registered_child(self, session_id, root_session_id):
        agent = self._agents.get(session_id)
        if agent is None:
            return None
        identity = agent["identity"]
        parent = self._agents.get(identity.get("parent_session_id"))
        if (identity.get("depth", 0) <= 0 or identity["root_session_id"] != root_session_id
                or parent is None or parent["identity"]["root_session_id"] != root_session_id
                or identity["depth"] != parent["identity"].get("depth", 0) + 1):
            return None
        return agent

    def _child_identity(self, driver, payload):
        if (driver is not None and driver.is_interrupted) or self._closing is not None:
            return {"state": "cancelled", "code": "turn_cancelled"}
        sender_id = driver.identity["session_id"] if driver is not None else payload.get("parent_session_id")
        sender = self._agents.get(sender_id)
        if sender is None:
            return {"state": "rejected", "code": "agent_not_found"}
        owner = driver if driver is not None else sender_id
        source_identity = driver.identity if driver is not None else sender["identity"]
        source_turn = source_identity["turn_id"] if driver is not None else uuid4().hex
        session_id, call_id = payload.get("session_id"), payload["call_id"]
        key = source_turn, call_id
        reserved = self._children.get(key)
        if reserved is not None:
            if reserved["owner"] is not owner or reserved["session_id"] != session_id:
                return {"state": "rejected", "code": "invalid_child_identity"}
            return dict(reserved["identity"])
        root_session_id = source_identity["root_session_id"]
        original = self._registered_child(session_id, root_session_id) if session_id is not None else None
        if session_id is not None and original is None:
            return {"state": "rejected", "code": "invalid_child_identity"}
        source = original["identity"] if original is not None else {
            "session_id": uuid4().hex, "parent_session_id": sender_id,
            "depth": source_identity.get("depth", 0) + 1}
        identity = {"session_id": source["session_id"], "turn_id": uuid4().hex, "run_id": uuid4().hex,
                    "root_session_id": root_session_id, "root_turn_id": source_identity["root_turn_id"],
                    "parent_session_id": source["parent_session_id"], "parent_turn_id": source_turn,
                    "parent_call_id": call_id, "depth": source["depth"]}
        self._children[key] = {"identity": identity, "owner": owner, "sender_id": sender_id, "state": "reserved",
                               "session_id": session_id, "settled": asyncio.Event(),
                               "permission_mode": original.get("permission_ceiling", original["permission_mode"]) if original else sender["permission_mode"]}
        return dict(identity)

    def _child_start(self, driver, payload):
        identity = payload["identity"]
        key = identity.get("parent_turn_id"), identity.get("parent_call_id")
        reserved = self._children.get(key)
        sender = self._agents.get(reserved["sender_id"]) if reserved is not None else None
        owner = driver if driver is not None else reserved and reserved["sender_id"]
        is_continuation = payload.get("is_continuation", False)
        is_owner = reserved is not None and (
            reserved["owner"] is driver if driver is not None else reserved["owner"] == owner)
        if (not is_owner or reserved["identity"] != identity
                or reserved["state"] != "reserved" or type(is_continuation) is not bool
                or (reserved["session_id"] is not None and not is_continuation)):
            return {"state": "rejected", "code": "invalid_child_identity"}
        if (driver is not None and driver.is_interrupted) or self._closing is not None:
            reserved["state"] = "cancelled"
            return {"state": "cancelled", "code": "turn_cancelled"}
        sender_mode = driver.permission_mode if driver is not None else sender["permission_mode"]
        mode = payload.get("permission_mode") or reserved["permission_mode"]
        levels = {"read-only": 0, "workspace-write": 1, "danger-full-access": 2}
        ceiling = levels.get(reserved["permission_mode"], -1)
        if (mode not in levels or levels[mode] > ceiling
                or levels[mode] > levels[self._permission_mode]
                or (reserved["session_id"] is None and levels[mode] > levels.get(sender_mode, -1))):
            return {"state": "rejected", "code": "permission_denied"}
        reserved["state"] = "started"
        operation = "continue_agent" if is_continuation else "start_turn"
        delegation = {key: payload[key] for key in ("provider", "model", "reasoning_effort") if key in payload}
        if is_continuation:
            options = self._turn_options("", identity["session_id"], delegation or None)
        else:
            options = self._turn_options(payload["prompt"], delegation=delegation or None)
        _, task = self._launch(operation, options, identity, ImageBudget(()), mode)
        reserved["task"] = task
        return {"state": "accepted"}

    def _active_turn(self, session_id):
        for driver in self._turns.values():
            task = getattr(driver, "task", None)
            if driver.identity.get("session_id") == session_id and task is not None and not task.done():
                return driver
        return None

    def _release_wake(self, _completed):
        if self._closing is not None:
            return
        ready = [session_id for session_id in tuple(self._pending_wakes) if self._active_turn(session_id) is None]
        for session_id in ready:
            self._pending_wakes.discard(session_id)
            self._agent_wake({"session_id": session_id})

    def _agent_wake(self, payload, root_session_id=None):
        if self._closing is not None:
            return {"state": "cancelled", "code": "application_closed"}
        session_id = payload["session_id"]
        agent = self._agents.get(session_id)
        if agent is None or (root_session_id is not None and agent["identity"]["root_session_id"] != root_session_id):
            return {"state": "rejected", "code": "agent_not_found"}
        active = self._active_turn(session_id)
        if active is not None:
            # 子运行时看不到父轮次仍在跑，等它结束后再续，避免两条模型请求叠在同一会话上。
            self._pending_wakes.add(session_id)
            active.task.add_done_callback(self._release_wake)
            return {"state": "accepted"}
        identity = {**agent["identity"], "turn_id": uuid4().hex}
        self._launch("continue_agent", self._turn_options("", session_id), identity, ImageBudget(()), agent["permission_mode"])
        return {"state": "accepted"}

    async def _resource_host(self, operation, payload, driver=None):
        if operation in ("shell_prepare", "shell_execute", "shell_join") and (self._closing is not None or self._storage_failure is not None):
            raise ApplicationError("application_closed")
        if operation == "shell_prepare":
            mode = payload["permission_mode"]
            if driver is not None and mode != driver.permission_mode:
                raise ApplicationError("permission_denied")
            return await self._shells.prepare(mode)
        if operation == "shell_execute":
            return await self._execute_shell(payload, driver)
        if operation == "shell_join":
            return await self._shells.join(payload["owner"], payload["token"])
        if operation == "shell_cancel":
            await self._shells.cancel(payload["token"])
            return True
        if operation == "shell_dispose":
            return await self._shells.dispose(payload["owner"])
        raise ApplicationError("host_operation_denied")

    async def _execute_shell(self, payload, driver):
        owner, token, mode = payload["owner"], payload["token"], payload["permission_mode"]
        background = payload.get("background", False)
        if type(background) is not bool or background != (driver is None):
            raise ApplicationError("host_operation_denied")
        agent = self._agents.get(owner)
        if agent is None or agent["permission_mode"] != mode or owner in self._stopped_agents:
            raise ApplicationError("permission_denied")
        if driver is not None and (driver.identity["session_id"] != owner or driver.permission_mode != mode):
            raise ApplicationError("permission_denied")

        async def append(channel, text):
            if token.startswith("bash-"):
                await self._append_job(token, channel, text)

        executing = asyncio.create_task(self._shells.execute(
            owner, token, payload["command"], mode, payload.get("timeout_ms"), append,
            background=background, promote=payload.get("promote") is True))
        if driver is None:
            return await executing
        driver.interruptible.add(executing)
        if driver.is_interrupted:
            executing.cancel()
        try:
            return await executing
        finally:
            driver.interruptible.discard(executing)

    async def _append_job(self, job_id, channel, text):
        runtime = self._runtime
        assert runtime is not None
        encoded = runtime.encode({"job_id": job_id, "channel": channel, "text": text})

        async def output_host(operation, value):
            if operation == "background_identity":
                return {"job_id": job_id}
            return await self._control_host(operation, value)

        await runtime.invoke("job_append", encoded, output_host)

    def _start_background(self, payload):
        if self._closing is not None or self._storage_failure is not None:
            raise ApplicationError("application_closed")
        if payload.get("operation") != "drive_job" or type(payload.get("payload")) is not dict:
            raise ApplicationError("host_operation_denied")
        runtime = self._runtime
        assert runtime is not None
        request = payload["payload"]
        encoded = runtime.encode(request)

        async def background_host(operation, value):
            if operation == "background_identity":
                return {"job_id": request["job_id"]}
            if operation == "shell_execute" and value.get("token") != request["job_id"]:
                raise ApplicationError("permission_denied")
            return await self._control_host(operation, value)

        return self._background.start(self._drive(runtime.invoke("drive_job", encoded, background_host)))

    async def _resource_signal(self, operation, payload):
        key = payload["key"]
        if type(key) is not str or not key:
            raise ApplicationError("invalid_resource_key")
        change = self._resource_changes.setdefault(key, {"generation": 0, "event": asyncio.Event()})
        if operation == "job_signal":
            change["generation"] += 1
            change["event"].set()
        if operation != "job_wait":
            return change["generation"]
        timeout_ms = payload.get("timeout_ms")
        if timeout_ms is not None and (type(timeout_ms) is not int or timeout_ms < 0):
            raise ApplicationError("invalid_background_timeout")
        try:
            async with asyncio.timeout(None if timeout_ms is None else timeout_ms / 1000):
                while change["generation"] == payload["generation"]:
                    change["event"].clear()
                    if change["generation"] == payload["generation"]:
                        await change["event"].wait()
        except TimeoutError:
            pass
        return change["generation"]

    async def _storage_write(self, operation, *arguments):
        if self._storage_failure is not None:
            raise self._storage_failure
        try:
            result = await operation(*arguments)
        except ApplicationError as error:
            if error.code.startswith("storage"):
                self._storage_failure = error
            raise
        self._storage_generation += 1
        self._storage_changed.set()
        return result

    async def _control_host(self, operation: str, payload: Value) -> Value:
        if operation in ("permission_options", "host_permission_options"):
            return {"permission_mode": self._permission_mode, "approval_policy": self._approval_policy}
        if operation == "resource_id":
            return uuid4().hex
        if operation.startswith("shell_"):
            return await self._resource_host(operation, payload)
        if operation in ("job_signal", "job_generation", "job_wait"):
            return await self._resource_signal(operation, payload)
        if operation == "background_start":
            return self._start_background(payload)
        if operation == "background_wait":
            return await self._background.wait(payload["token"], payload.get("timeout_ms"))
        if operation == "background_cancel":
            return self._background.cancel(payload["token"])
        if operation in ("agent_generation", "agent_notify", "agent_wait"):
            session_id = payload["session_id"]
            change = self._agent_changes.setdefault(session_id, {"generation": 0, "event": asyncio.Event()})
            if operation == "agent_notify":
                change["generation"] += 1
                change["event"].set()
            if operation == "agent_wait":
                while change["generation"] == payload["generation"]:
                    if self._closing is not None:
                        raise ApplicationError("application_closed")
                    change["event"].clear()
                    if change["generation"] == payload["generation"]:
                        await change["event"].wait()
            return change["generation"]
        if operation == "child_identity":
            return self._child_identity(None, payload)
        if operation == "child_start":
            return self._child_start(None, payload)
        if operation == "agent_wake":
            return self._agent_wake(payload)
        if operation == "storage_info":
            return await self._store.info()
        if operation == "storage_service":
            return await self._store.service(payload["operation"], payload["payload"])
        if operation == "storage_handle":
            name = payload["operation"]
            if name in ("append", "flush"):
                return await self._storage_write(self._store.handle, name, payload["payload"])
            return await self._store.handle(name, payload["payload"])
        if operation == "storage_append_batch":
            return await self._storage_write(self._store.append_batch, payload["events"])
        if operation == "storage_frame":
            self._trees.publish(payload["root_session_id"], payload)
            return None
        if operation == "storage_generation":
            return self._storage_generation
        if operation == "storage_wait":
            if self._closing is not None:
                raise ApplicationError("application_closed")
            while self._storage_generation == payload["generation"]:
                if self._closing is not None:
                    raise ApplicationError("application_closed")
                self._storage_changed.clear()
                if self._storage_generation == payload["generation"]:
                    await self._storage_changed.wait()
            return self._storage_generation
        if operation == "storage_flush":
            if self._storage_failure is not None:
                raise self._storage_failure
            try:
                return await self._store.flush()
            except ApplicationError as error:
                self._storage_failure = error
                raise
        if operation == "storage_load_tree":
            try:
                tree = await self._store.load_tree(payload["root_session_id"])
            except ApplicationError as error:
                if error.code == "invalid_request":
                    raise ApplicationError("session_not_found") from error
                raise
            for header in tree["headers"]:
                identity = {key: header[key] for key in (
                    "session_id", "root_session_id", "depth", "parent_session_id",
                    "parent_turn_id", "parent_call_id", "run_id") if header.get(key) is not None}
                identity["root_turn_id"] = uuid4().hex
                self._agents[header["session_id"]] = {"identity": identity,
                    "permission_mode": header["permission_mode"]}
            return tree
        if operation == "storage_query":
            return await self._store.query(payload["operation"], payload["payload"])
        if operation == "clock":
            return sample_clock()
        if operation == "control":
            return None
        if operation in ("tree_wait", "tree_observe", "tree_state") and isinstance(payload, dict):
            session_id = payload["session_id"]
            agent = self._agents.get(session_id)
            if agent is None:
                raise ApplicationError("session_not_found")
            root = agent["identity"]["root_session_id"]
            if operation == "tree_wait":
                return await self._trees.wait(root)
            if operation == "tree_observe":
                return await self._trees.observe(root, payload.get("after_event_id", 0))
            return {"is_settled": self._trees.is_settled(root)}
        if operation == "child_wait" and isinstance(payload, dict):
            source = payload["parent_session_id"], payload["parent_turn_id"]
            selected_calls = set(payload["call_ids"])
            creating = [task for task, owner in self._native_calls.items()
                        if owner[:2] == source and owner[2] in selected_calls]
            if creating:
                await asyncio.wait(creating)
            entries = [entry for entry in self._children.values()
                       if entry["identity"]["parent_session_id"] == payload["parent_session_id"]
                       and entry["identity"]["parent_turn_id"] == payload["parent_turn_id"]
                       and entry["identity"]["parent_call_id"] in selected_calls]
            if entries:
                await asyncio.gather(*(entry["settled"].wait() for entry in entries))
                jobs = [entry["task"] for entry in entries if "task" in entry]
                if jobs:
                    await asyncio.wait(jobs)
            return None
        if operation == "owner_wait" and isinstance(payload, dict):
            session_id = payload["session_id"]
            active = [driver.task for driver in tuple(self._turns.values())
                      if driver.identity["session_id"] == session_id]
            if active:
                await asyncio.wait(active)
            return None
        if operation == "stop_driver" and isinstance(payload, dict):
            self._stopped_agents.add(payload["session_id"])
            for driver in tuple(self._turns.values()):
                if driver.identity["session_id"] == payload["session_id"]:
                    driver.wake(True)
            return None
        if operation in ("signal", "frame") and isinstance(payload, dict):
            driver = self._turns.get(payload["turn_id"])
            if driver is not None:
                if operation == "frame":
                    driver.publish(payload)
                else:
                    driver.wake(payload["is_interrupt"] is True)
            return None
        raise ApplicationError("host_operation_denied")

    async def _control(self, operation: str, payload: Value) -> Value:
        runtime = self._check_turn_backend()
        encoded = runtime.encode(payload)
        return await _settle(self._track(runtime.invoke(operation, encoded, self._control_host)))

    async def cancel_turn(self, session_id: str, turn_id: str) -> bool:
        """请求取消当前实例中匹配的轮次。"""
        return (await self._control("cancel_turn", {"session_id": session_id, "turn_id": turn_id})) is True

    async def get_approval(self, request_id: str) -> Value:
        """查询与观察者无关的在途审批。"""
        return await self._control("get_approval", {"request_id": request_id})

    async def respond_approval(self, request_id: str, decision: str) -> bool:
        """答复一次未决审批；过期或未知请求返回 False。"""
        return (await self._control("respond_approval", {"request_id": request_id, "decision": decision})) is True

    async def _close_resources(self):
        errors = []
        for close in (self._shells.aclose, self._background.aclose, self._tools.aclose, self._store.close):
            try:
                await close()
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("应用资源未能全部释放", errors)

    async def _close(self):
        runtime = self._runtime
        assert runtime is not None
        failure = None
        try:
            if self._is_turn_backend and self._storage_failure is None:
                await runtime.invoke("close_turns", runtime.encode(None), self._control_host)
            if self._storage_failure is not None:
                for driver in tuple(self._turns.values()):
                    driver.wake(True)
                await self._shells.aclose()
                await self._background.aclose()
            while self._invocations:
                await asyncio.wait(tuple(self._invocations))
            try:
                await runtime.close(self._control_host)
            except ApplicationError:
                if self._storage_failure is not None:
                    raise self._storage_failure from None
                raise
        except Exception as error:
            failure = error
            raise
        finally:
            try:
                await self._close_resources()
            except Exception as cleanup:
                if isinstance(failure, ApplicationError):
                    raise ApplicationError(failure.code, {"cleanup_failed": True}) from cleanup
                raise
            finally:
                self._runtime = None

    async def aclose(self) -> None:
        """停止接纳并等待在途调用；重复关闭观察同一个释放结果。"""
        self._check_access()
        if self._closing is None:
            self._closing = asyncio.create_task(self._drive(self._close()))
            self._storage_changed.set()
            for change in self._agent_changes.values():
                change["event"].set()
        await _settle(self._closing)

    async def _open(self, spec: ApplicationSpec) -> None:
        runtime = self._runtime
        assert runtime is not None

        async def open_runtime():
            self._is_turn_backend = await runtime.open(spec) is True

        await _settle(asyncio.create_task(self._drive(open_runtime())))


@asynccontextmanager
async def open_application(spec: ApplicationSpec):
    """装配可信 Lua 目录；失败或取消时，先结算启动再释放已注册资源。"""
    limit = spec.max_context
    if limit is not None and (type(limit) is not int or not 0 < limit <= MAX_CONTEXT):
        raise ApplicationError("invalid_max_context")
    steps = spec.max_steps
    if steps is not None and (type(steps) is not int or steps <= 0):
        raise ApplicationError("invalid_max_steps")
    parallel = spec.max_parallel_tool_calls
    if type(parallel) is not int or not 1 <= parallel <= MAX_CONTEXT:
        raise ApplicationError("invalid_max_parallel_tool_calls")
    if not isinstance(spec.tool_modules, Mapping):
        raise ApplicationError("invalid_tool_modules")
    for value, code in ((spec.max_parallel_model_calls, "invalid_max_parallel_model_calls"),
                        (spec.max_parallel_capability_calls, "invalid_max_parallel_capability_calls")):
        if value is not None and (type(value) is not int or not 1 <= value <= MAX_CONTEXT):
            raise ApplicationError(code)
    if spec.max_parallel_model_calls is None:
        raise ApplicationError("invalid_max_parallel_model_calls")
    runtime = EmbeddedRuntime(spec)
    permission = await runtime.permission(spec)
    spec = replace(spec, permission_mode=permission["permission_mode"],
                   approval_policy=permission["approval_policy"], permission_preset=None)
    workspace = None
    if spec.workspace is not None:
        try:
            workspace = Path(spec.workspace).expanduser().resolve(strict=True)
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            raise ApplicationError("invalid_workspace") from error
    spec = replace(spec, workspace=workspace,
                   extra_writable_dirs=freeze_extra_writable_dirs(spec.extra_writable_dirs))
    tools = ToolProcesses(workspace, spec.permission_mode,
                          max_parallel_tool_calls=parallel, tool_modules=spec.tool_modules)
    if spec.max_parallel_capability_calls is not None:
        tools.capability_slots = asyncio.Semaphore(spec.max_parallel_capability_calls)
    app = Application(runtime, spec, tools)
    try:
        await app._open(spec)
        yield app
    except BaseException as error:
        try:
            await app.aclose()
        except BaseException as cleanup:
            if cleanup is error:
                raise
            raise BaseExceptionGroup("应用运行与关闭均未成功", [error, cleanup]) from None
        raise
    else:
        await app.aclose()
