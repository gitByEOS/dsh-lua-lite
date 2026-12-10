"""界面控制器只调用应用，不拥有轮次或权限裁决。"""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.channels.tui.state import TuiState
from dsh_lua.channels.tui.commands import CommandResult, candidates, classify
from dsh_lua.channels.tui.popups import PopupManager


class TuiController:
    def __init__(self, spec: ApplicationSpec, *, project_id=None, session_id=None):
        self.spec = spec
        self.project_id = project_id
        self.initial_session = session_id
        self.state = TuiState()
        self.state.is_history = spec.profile == "history"
        self.app = None
        self._stack = AsyncExitStack()
        self._observers = {}
        self._observer_revisions = {}
        self._latest_frames = {}
        self._tree_cursors = {}
        self._view_generation = 0
        self._closing = None
        self._is_submitting = False
        self._is_viewing_history = False
        self._drafts = {}
        self._page_lock = asyncio.Lock()
        self._pending_approvals = {}
        self._popups = PopupManager(self)
        self.on_change = lambda: None
        self.status_code = 0
        self.permission_options = {}
        self.session_route = None

    def changed(self):
        self.on_change()

    def cycle_permission(self):
        """在已有三档间循环。历史和子会话不改授权。"""
        if self.app is None or self.is_read_only:
            return None
        modes = ("read-only", "workspace-write", "danger-full-access")
        current = self.app._permission_mode
        mode = modes[(modes.index(current) + 1) % len(modes)] if current in modes else modes[0]
        self.app.set_permission_mode(mode)
        self.spec = replace(self.spec, permission_mode=mode)
        self.permission_options = {**self.permission_options, "permission_mode": mode}
        return mode

    @property
    def is_read_only(self):
        return self.state.is_history or self.state.is_child or self._is_viewing_history

    def command_availability(self, name):
        if self._closing or self.state.mode in {"closing", "closed"}:
            return "应用正在关闭"
        if name in {"/new", "/stop", "/resume"} and self.state.is_history:
            return "只读历史模式不可执行"
        if name == "/stop" and (self.state.is_child or not self.state.current_turns.get(self.state.session_id)):
            return "当前没有可停止的根轮次"
        if name == "/model" and (self.state.is_history or self.state.is_child or not self.state.session_id):
            return "当前没有可切换模型的根会话"
        if name in {"/new", "/resume"} and self._is_submitting:
            return "正在提交，请稍后重试"
        return "可用"

    def command_candidates(self, text):
        return candidates(text, self.command_availability)

    async def execute_command(self, text):
        intent = classify(text)
        session = self.state.session_id
        turn = self.state.current_turns.get(session)
        if intent.kind == "error":
            return self._command_error(intent.message)
        if intent.kind == "text":
            accepted = await self.submit(intent.text)
            return CommandResult("submitted" if accepted else "error", message=self.state.notice)
        availability = self.command_availability(intent.name)
        if availability != "可用":
            return self._command_error(availability)
        try:
            return await self._execute_local(intent, session, turn)
        except ApplicationError as error:
            return self._command_error(f"无法完成：{error.code}")

    async def _execute_local(self, intent, session, turn):
        if intent.name == "/new":
            self.new_session()
            return CommandResult("new", message="已准备新对话，原会话继续执行")
        if intent.name == "/stop":
            return await self._stop_bound(session, turn)
        if intent.name == "/model":
            return await self.select_model(intent.argument)
        if intent.name == "/resume" and intent.argument:
            return await self.resume_session(intent.argument)
        if intent.name == "/quit":
            try:
                await self.close()
            except ApplicationError:
                return CommandResult("error", message=self.state.notice)
            return CommandResult("quit", message="资源已释放")
        popup = await self.open_popup(intent.name[1:], intent.argument)
        return CommandResult("popup", popup)

    def _command_error(self, message):
        self.state.notice = message
        self.changed()
        return CommandResult("error", message=message)

    async def open_popup(self, kind, target=None):
        return await self._popups.open(kind, target)

    async def perform_popup(self, action, target, payload=None):
        try:
            return await self._popups.perform(action, target, payload)
        except ApplicationError as error:
            return self._command_error(f"无法完成：{error.code}")

    async def _stop_bound(self, session, turn):
        if not turn or not await self.app.cancel_turn(session, turn):
            return self._command_error("该轮次已结束，未发送停止请求")
        if self.state.session_id == session and self.state.current_turns.get(session) == turn:
            self.state.turn_state = "stopping"
            self.state.notice = "正在停止所选轮次"
            self.changed()
        return CommandResult("stopped", {"session_id": session, "turn_id": turn}, "已请求停止，等待真实终态")

    async def open(self):
        self.app = await self._stack.enter_async_context(open_application(self.spec))
        if not self.state.is_history:
            self.permission_options = await self.app.invoke("permission_options", {})
        if self.project_id is None:
            self.project_id = (await self.app.invoke("project_info", {}))["project_id"]
        if self.initial_session:
            await self.select(self.initial_session, until_latest=True)
            if self.state.session_id == self.initial_session and not self.state.is_history and not self.state.is_child:
                await self._restore_model(self.initial_session)
        self.changed()

    async def sessions(self):
        return (await self.app.invoke("list_sessions", {"project_id": self.project_id}))["sessions"]

    async def resume_session(self, session_id):
        availability = self.command_availability("/resume")
        if availability != "可用":
            return self._command_error(availability)
        headers = await self.sessions()
        header = next((item for item in headers if item["session_id"] == session_id), None)
        if header is None:
            return self._command_error("无法找到本项目的会话，请从 /resume 列表选择")
        if header.get("depth", 0) > 0:
            return self._command_error("无法继续子会话，请选择所属根对话")
        await self.select(session_id, until_latest=True)
        if self.state.session_id != session_id:
            raise ApplicationError("view_superseded")
        await self._restore_model(session_id)
        return CommandResult("resumed", message="已准备继续；输入消息后发送")

    async def _restore_model(self, session_id):
        """只读查看和子会话不改显示。没有记下模型时继续显示启动时确认的模型。"""
        if self.state.is_history or self.state.is_child or self.state.session_id != session_id:
            return
        try:
            route = await self.app.invoke("model_selection", {"session_id": session_id})
        except ApplicationError:
            route = None
        self.session_route = self._public_route(route)

    async def select_model(self, model):
        """记下当前根的下一次模型。相同选择不重复写。不发送这一轮。"""
        if self.state.is_history or self.state.is_child or not self.state.session_id:
            return self._command_error("当前没有可切换模型的根会话")
        if not isinstance(model, str) or not model.strip():
            return self._command_error("请写明模型名")
        options = getattr(self.spec.model_transport, "request_options", None)
        provider = options.get("provider") if isinstance(options, dict) else None
        if not isinstance(provider, str) or not provider.strip():
            provider = "Responses"
        route = await self.app.invoke("select_model", {"session_id": self.state.session_id, "provider": provider, "model": model})
        self.session_route = self._public_route(route)
        self.state.notice = "已记下模型，下一条消息开始使用"
        self.changed()
        return CommandResult("model", self.session_route, self.state.notice)

    def _public_route(self, route):
        if not isinstance(route, dict):
            return None
        model = route.get("model")
        if not isinstance(model, str) or not model.strip():
            return None
        kept = {"model": model}
        for key in ("provider", "reasoning_effort"):
            value = route.get(key)
            if isinstance(value, str) and value.strip():
                kept[key] = value
        return kept

    async def select(self, session_id, *, until_latest=False):
        if self._is_submitting or self._closing:
            return
        self._view_generation += 1
        generation = self._view_generation
        headers = await self.sessions()
        if generation != self._view_generation:
            return
        header = next((item for item in headers if item["session_id"] == session_id), None)
        if header is None:
            raise ApplicationError("session_not_found")
        self._drafts[self.state.session_id] = self.state.draft
        self._is_viewing_history = False
        self.state.select(session_id, root_session_id=header["root_session_id"], is_child=header.get("depth", 0) > 0)
        self.state.draft = self._drafts.get(session_id, "")
        await self.next_page()
        if until_latest:
            await self._follow_to_latest(generation)
        if generation != self._view_generation:
            return
        for frame in self._latest_frames.get(header["root_session_id"], {}).values():
            if not self.state.is_child or frame.get("session_id") == session_id:
                self.state.apply(frame)
        self.state.notice = "只读查看子会话" if self.state.is_child else "已打开会话"
        self.changed()

    def new_session(self):
        if self._is_submitting or self._closing:
            return
        self._view_generation += 1
        self._drafts[self.state.session_id] = self.state.draft
        self._is_viewing_history = False
        self.state.select(None)
        self.state.draft = self._drafts.get(None, "")
        self.session_route = None
        self.state.notice = "新对话"
        self.changed()

    async def next_page(self):
        async with self._page_lock:
            await self._next_page()

    async def _next_page(self):
        if self.state.session_id is None:
            return
        selected = self.state.session_id
        is_child = self.state.is_child
        operation = "read_events" if is_child else "read_tree_events"
        key = "session_id" if is_child else "root_session_id"
        cursor_key = "after_seq" if is_child else "after_event_id"
        page = await self.app.invoke(operation, {"project_id": self.project_id, key: selected,
                                               cursor_key: self.state.history_cursor, "limit": 100})
        if selected != self.state.session_id:
            return
        for frame in page["events"]:
            self.state.apply(frame)
        self.state.history_cursor = max(self.state.history_cursor, page["next_" + cursor_key])
        self.state.notice = f"已读取 {len(page['events'])} 条记录；下一页继续"
        self.changed()

    async def _follow_to_latest(self, generation):
        """续会话要落到结尾。历史查看仍停在第一页，由下一条命令继续翻。"""
        while generation == self._view_generation:
            before = self.state.history_cursor
            await self.next_page()
            if self.state.history_cursor == before:
                return

    async def submit(self, text):
        if self._is_submitting or self._closing:
            return False
        self.state.draft = text
        if not text.strip():
            return False
        if self.is_read_only:
            self.state.notice = "当前记录只供查看，请选择可执行的根会话"
            self.changed()
            return False
        self._is_submitting = True
        self.state.mode = "submitting"
        self.state.notice = "正在提交"
        self.changed()
        try:
            handle = await self.app.start_turn(RunInput(text, session_id=self.state.session_id))
            if self.state.session_id is None:
                self.state.select(handle.session_id)
            self.state.draft = ""
            self.state.current_turns[handle.session_id] = handle.turn_id
            self.state.turn_state = "running"
            self.state.notice = "正在生成"
            self._observe(handle.session_id)
            return True
        except ApplicationError as error:
            self.state.notice = f"未能提交：{error.code}"
            return False
        finally:
            self._is_submitting = False
            self.state.mode = "ready"
            self.changed()

    def _observe(self, root):
        self._observer_revisions[root] = self._observer_revisions.get(root, 0) + 1
        task = self._observers.get(root)
        if task is not None and not task.done():
            return
        task = asyncio.create_task(self._watch(root))
        self._observers[root] = task
        task.add_done_callback(lambda done: self._report_observer(root, done))

    def _report_observer(self, root, task):
        if task.cancelled():
            return
        error = task.exception()
        if self._closing is not None:
            return
        if error is not None:
            self.state.notice = f"观察失败：{error.code if isinstance(error, ApplicationError) else 'application_failed'}"
            self.changed()

    async def _watch(self, root):
        cursor = self._tree_cursors.get(root, 0)
        while self._closing is None:
            revision = self._observer_revisions.get(root, 0)
            page = await self.app.invoke("observe", {"session_id": root, "after_event_id": cursor})
            cursor = page["cursor"]
            self._tree_cursors[root] = cursor
            for frame in page["events"]:
                if frame["kind"] == "approval_requested":
                    self._pending_approvals[frame["request_id"]] = frame
                if frame["kind"] == "approval_resolved":
                    self._pending_approvals.pop(frame["request_id"], None)
                key = (frame.get("session_id"), frame.get("turn_id"), frame["kind"], frame.get("call_id"), frame.get("stream_id"))
                cache = self._latest_frames.setdefault(root, {})
                cache[key] = frame
                if len(cache) > 500:
                    cache.pop(next(iter(cache)))
                if self.state.root_session_id == root and (not self.state.is_child or frame.get("session_id") == self.state.session_id):
                    self.state.apply(frame)
            self.changed()
            await self.refresh_work(root)
            self.changed()
            if page["is_settled"]:
                result = await self.app.invoke("wait", {"session_id": root})
                if revision != self._observer_revisions.get(root, 0):
                    continue
                if self.state.session_id == root:
                    self.state.notice = {"succeeded": "本轮完成", "cancelled": "本轮已取消", "failed": "本轮失败"}[result["state"]]
                    if result["state"] == "failed":
                        self.state.notice += "：" + result.get("code", "turn_failed")
                    self.changed()
                return

    async def refresh_work(self, root=None):
        selected = root or self.state.root_session_id
        if not selected or self.state.is_history or self._closing:
            return
        try:
            agents = (await self.app.invoke("list_agents", {"session_id": selected}))["agents"]
            jobs = {}
            for agent in agents:
                page = await self.app.invoke("job_list", {"session_id": agent["session_id"]})
                jobs.update({(agent["session_id"], job["job_id"]): job for job in page["jobs"]})
            if self.state.root_session_id == selected:
                self.state.agents = {agent["session_id"]: agent for agent in agents}
                self.state.jobs = jobs
        except ApplicationError as error:
            if error.code not in {"agent_not_found", "session_not_found", "jobs_unavailable"}:
                raise

    async def approval(self, request_id):
        return await self.app.get_approval(request_id)

    async def respond(self, request_id, decision):
        accepted = await self.app.respond_approval(request_id, decision)
        if not accepted:
            self.state.approvals.pop(request_id, None)
            self.state.notice = "该确认请求已失效"
        self.changed()
        return accepted

    async def cancel(self):
        session = self.state.session_id
        turn = self.state.current_turns.get(session)
        return (await self._stop_bound(session, turn)).kind == "stopped"

    async def close(self):
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await asyncio.shield(self._closing)

    async def _close(self):
        self.state.mode = "closing"
        self.state.notice = "正在释放会话资源"
        self.changed()
        try:
            await self._stack.aclose()
        except BaseException:
            self.status_code = 1
            self.state.notice = "无法确认全部资源已释放"
            raise
        finally:
            for task in self._observers.values():
                task.cancel()
            await asyncio.gather(*self._observers.values(), return_exceptions=True)
            self.state.mode = "closed"
            self.changed()
