"""主屏幕追加事实，非全屏底带只拥有草稿和临时交互。"""

import asyncio
from contextlib import suppress
import json
import time

from prompt_toolkit.document import Document
from rich.console import Console
from rich.text import Text

from dsh_lua import ApplicationError
from dsh_lua.channels.tui import theme
from dsh_lua.channels.tui.printer import FactPrinter
from dsh_lua.channels.tui.screen import (
    POP_PANEL_ROWS, PopView, ViewSnapshot, command_text, pop_detail_lines, pop_text, work_summary,
)
from dsh_lua.channels.tui.state import safe_text
from dsh_lua.channels.tui.statusline import build_statusline
from dsh_lua.channels.tui.terminal import TerminalBand


class TuiApp:
    def __init__(self, controller, *, input=None, output=None, statusline_command=None):
        self.controller = controller
        self.ready = asyncio.Event()
        self.exit_status = 0
        self._view_state = "opening"
        self._tasks = set()
        self._pending_submission = None
        self._close_task = None
        self._pop = None
        self._return_view = None
        self._parent_pop = None
        self._suspended_pop = None
        self._pop_generation = 0
        self._command_candidates = []
        self._command_selected = 0
        self._is_command_open = False
        self._dismissed_command = None
        self._dismissed_requests = set()
        self._request_views = {}
        self._opening_request = None
        self._is_loading = False
        self._rendered_session = controller.state.session_id
        self._has_rendered_context = False
        self._started_at = time.monotonic()
        self._statusline_command = statusline_command.strip() if isinstance(statusline_command, str) and statusline_command.strip() else None
        self._statusline_output = None
        self._statusline_task = None
        self._statusline_at = 0.0
        options = getattr(controller.spec.model_transport, "request_options", {})
        self._model_info = {key: options[key] for key in ("model", "provider", "effort", "max_context") if key in options}
        self._model_info.update(permission_mode=controller.spec.permission_mode, approval_policy=controller.spec.approval_policy,
                                permission_preset=controller.spec.permission_preset)
        if controller.spec.max_context is not None:
            self._model_info["max_context"] = controller.spec.max_context
        self.band = TerminalBand(self.panel_text, self.status_text, self.hint_text, self._on_key, self._input_changed,
                                 input=input, output=output, panel_open=self._wants_panel, panel_rows=self._panel_rows)
        self.printer = FactPrinter(self.band.print_above, lambda: self.band.width)
        controller.on_change = self._changed
        controller.state.on_fact = self._fact

    @property
    def pop(self):
        return self._pop

    @property
    def printed(self):
        return tuple(self.printer.records)

    def _fact(self, event):
        self.printer.enqueue(event, self.controller.state.session_id)

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def _finished(self, task):
        self._tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None and self._view_state == "ready":
            self.controller.state.notice = "无法确认全部资源已释放" if self.controller.status_code else "无法完成：" + (error.code if isinstance(error, ApplicationError) else "application_failed")
            self.band.invalidate()

    async def run_async(self):
        printer_task = asyncio.create_task(self.printer.run())
        refresh_task = None
        try:
            await self.controller.open()
            self._model_info.update(self.controller.permission_options)
            self._view_state = "ready"
            self._changed()
            refresh_task = asyncio.create_task(self._refresh())
            await self.band.run()
        except ApplicationError as error:
            self.exit_status = 2
            await self.band.print_above(Text("无法打开对话：" + error.code, style=theme.FAILED))
        finally:
            self._view_state = "closing"
            if refresh_task is not None:
                refresh_task.cancel()
                with suppress(asyncio.CancelledError):
                    await refresh_task
            self.controller.on_change = lambda: None
            try:
                await self.controller.close()
            except BaseException:
                self.exit_status = 1
            try:
                await self.printer.drain()
            except Exception:
                self.exit_status = 1
            if self._statusline_task is not None:
                self._statusline_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._statusline_task
            for task in tuple(self._tasks):
                task.cancel()
            if self._tasks:
                await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
            printer_task.cancel()
            with suppress(asyncio.CancelledError):
                await printer_task
            self.controller.state.on_fact = lambda event: None
            self._view_state = "closed"
        return self.exit_status

    async def _refresh(self):
        while self._view_state == "ready":
            if self.band.application.is_running:
                self.ready.set()
            await asyncio.sleep(theme.ANIMATION_INTERVAL)
            self._schedule_statusline()
            if self.printer.issue is not None:
                self.controller.state.notice = "正文打印失败，正在安全退出"
                self.exit_status = 1
                self.request_close()
                return
            if self._needs_pulse():
                self.band.invalidate()
            if int((time.monotonic() - self._started_at) / theme.ANIMATION_INTERVAL) % 5 == 0:
                before = self._work_stamp()
                try:
                    await self.controller.refresh_work()
                except ApplicationError:
                    if self._view_state == "ready":
                        raise
                    return
                if self._work_stamp() != before:
                    self._changed()

    def _needs_pulse(self):
        """只有运行、停止或待答复时才重画，空闲底带停在原地。"""
        state = self.controller.state
        if state.turn_state in {"running", "stopping"} or state.approvals or state.questions:
            return True
        active = {"queued", "running", "stopping", "scheduled", "pending"}
        return any(item.get("depth") and item.get("state") in active for item in state.agents.values())

    def _work_stamp(self):
        state = self.controller.state
        agents = tuple(sorted(
            (sid, item.get("state"), item.get("name"), item.get("depth"))
            for sid, item in state.agents.items()
        ))
        jobs = []
        for key, job in state.jobs.items():
            mark = job.get("state") if isinstance(job, dict) else job
            jobs.append((key, mark))
        return agents, tuple(sorted(jobs, key=repr))

    def _changed(self):
        if self._view_state != "ready":
            return
        state = self.controller.state
        if state.session_id != self._rendered_session or not self._has_rendered_context:
            self._has_rendered_context = True
            self._rendered_session = state.session_id
            self._pop_generation += 1
            self._pop = self._return_view = self._parent_pop = self._suspended_pop = None
            self._opening_request = None
        self._refresh_pending()
        self.band.invalidate()

    def _wants_panel(self):
        """空闲不顶开输入区。弹出层、斜杠候选，或还有预览和进行中的摘要时才占上区。"""
        if self._pop is not None or self._is_command_open:
            return True
        state = self.controller.state
        return bool(state.previews) or bool(work_summary(state, 0))

    def _panel_rows(self, width, room):
        """弹出层同一高度。预览和进行中的摘要仍按实际行数。"""
        if self._pop is not None or self._is_command_open:
            return min(room, POP_PANEL_ROWS)
        text = self.panel_text(width, room)
        lines = text.wrap(Console(width=max(1, width), force_terminal=True, color_system="truecolor"), max(1, width))
        return min(room, len(lines))

    def panel_text(self, width, height):
        if width < 20 or self.band.height < 8:
            return Text("终端尺寸不足，请放大后确认", style=theme.CANCELLED)
        if self._pop:
            return pop_text(self._pop, width, max(1, height - 1))
        if self._is_command_open:
            return command_text(self._command_candidates, self._command_selected, width, self.band.buffer.text,
                                visible_rows=max(1, height))
        rows = work_summary(self.controller.state, time.monotonic() - self._started_at)
        frames = sorted(self.controller.state.previews.values(), key=lambda item: item.get("channel") != "thinking")
        for frame in frames:
            if frame.get("channel") == "thinking":
                prefix = "思考 "
            else:
                mark = theme.REPLY_MARK
                prefix = mark + " " if frame["session_id"] == self.controller.state.session_id else mark + " " + frame["session_id"][:8] + " "
            rows.append(Text(prefix + safe_text(frame["text"]), style=theme.MUTED))
        return Text("\n").join(rows)

    def _shown_model(self):
        """没有会话选择时显示启动模型。续上或 /model 之后显示该会话记下的模型。"""
        info = dict(self._model_info)
        options = getattr(self.controller.spec.model_transport, "request_options", None)
        if isinstance(options, dict):
            for key in ("model", "provider", "effort", "max_context"):
                if key in options:
                    info[key] = options[key]
        route = getattr(self.controller, "session_route", None)
        if isinstance(route, dict) and isinstance(route.get("model"), str) and route["model"].strip():
            info["model"] = route["model"]
            if isinstance(route.get("provider"), str):
                info["provider"] = route["provider"]
            if isinstance(route.get("reasoning_effort"), str):
                info["effort"] = route["reasoning_effort"]
        return info

    def status_text(self, width):
        built = build_statusline(self.controller.state, self._shown_model(), width, uptime_s=time.monotonic() - self._started_at)
        output = self._statusline_output
        if not self._statusline_command or not output:
            return built
        if not built.plain:
            result = Text(output, style=theme.TEXT)
        else:
            result = built.copy()
            result.append(" · " + output, style=theme.TEXT)
        result.truncate(width)
        return result

    def _schedule_statusline(self):
        """未配置不启动进程。已配置按 300ms 防抖执行。"""
        command = self._statusline_command
        if not command:
            return
        task = self._statusline_task
        if task is not None and not task.done():
            return
        now = time.monotonic()
        if now - self._statusline_at < 0.3:
            return
        self._statusline_at = now
        self._statusline_task = asyncio.create_task(self._run_statusline(command))

    async def _run_statusline(self, command):
        payload = json.dumps({
            "model": self._shown_model().get("model"),
            "permission_mode": self._model_info.get("permission_mode"),
            "workspace": str(self.controller.spec.workspace or ""),
        }, ensure_ascii=False).encode()
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                "sh", "-c", command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(payload), 1)
        except asyncio.CancelledError:
            await _stop_process(process)
            raise
        except (OSError, asyncio.TimeoutError):
            await _stop_process(process)
            return
        line = next((item.strip() for item in stdout.decode(errors="replace").splitlines() if item.strip()), "")
        text = safe_text(line).strip()
        if text and text != self._statusline_output:
            self._statusline_output = text
            if self._view_state == "ready":
                self.band.invalidate()

    def hint_text(self):
        notice = safe_text(self.controller.state.notice)
        if any(word in notice for word in ("失败", "无法", "无效", "未知", "未能", "不存在", "拒绝", "失效")):
            return notice
        if self.band.height < 8 or self.band.width < 20:
            return "终端尺寸不足，请放大后确认"
        if self._pop:
            return ""
        if self.controller.state.approvals or self.controller.state.questions:
            return "有待答复请求 · /ask查看 · Ctrl+C只停止当前轮"
        if self.controller.is_read_only:
            return "只读查看 · /history浏览 · /resume继续根对话"
        return ""

    def _input_changed(self):
        if self._is_loading or self._view_state != "ready":
            return
        if self._pop:
            self._pop.query = self.band.buffer.text
        else:
            self.controller.state.draft = self.band.buffer.text
            self._refresh_commands()
        self.band.invalidate()

    def _load_prompt(self, text, cursor=None):
        self._is_loading = True
        try:
            self.band.buffer.set_document(Document(text, len(text) if cursor is None else min(cursor, len(text))), bypass_readonly=True)
        finally:
            self._is_loading = False
        self.band.invalidate()

    def _refresh_commands(self):
        text = self.band.buffer.text
        if self._dismissed_command is not None and text != self._dismissed_command:
            self._dismissed_command = None
        intent = text.lstrip()
        self._is_command_open = intent.startswith("/") and not intent.startswith("//") and not any(char.isspace() for char in intent) and text != self._dismissed_command
        self._command_candidates = self.controller.command_candidates(text) if self._is_command_open else []
        self._command_selected = min(self._command_selected, max(0, len(self._command_candidates) - 1))

    def _on_key(self, key):
        if key == "enter":
            self.submit()
        elif key == "c-j":
            self.band.buffer.insert_text("\n")
        elif key == "c-c":
            self.cancel_turn()
        elif key == "c-q":
            self._spawn(self.execute("/quit"))
        elif key == "escape":
            self.close_popup()
        elif key in {"up", "down"}:
            return self._choose(-1 if key == "up" else 1)
        elif key == "tab":
            self._complete()
        elif key == "s-tab":
            mode = self.controller.cycle_permission()
            if mode is not None:
                self._model_info["permission_mode"] = mode
        elif key == "space":
            return self._toggle_option()
        elif key in {"pageup", "pagedown"}:
            self._scroll_details(-1 if key == "pageup" else 1)
        elif key in {"c-l", "c-r"}:
            self._spawn(self.open_popup("history" if key == "c-l" else "ask"))
        elif key == "c-n":
            self._spawn(self.execute("/new"))
        else:
            return False
        return True

    def _choose(self, delta):
        if self._pop:
            question = self._pop.question
            count = len(question.get("options", ())) if question else len(self._pop.choices)
            if question and not count:
                return False
            self._pop.selected = (self._pop.selected + delta) % max(1, count)
        elif self._is_command_open and self._command_candidates:
            self._command_selected = (self._command_selected + delta) % len(self._command_candidates)
        else:
            return False
        self.band.invalidate()
        return True

    def _complete(self):
        if self._is_command_open and self._command_candidates:
            self._load_prompt(self._command_candidates[self._command_selected].name)
            self._dismissed_command = None
            self._refresh_commands()
        elif self._pop:
            self._choose(1)
        else:
            self.band.buffer.insert_text("\t")

    def _toggle_option(self):
        question = self._pop.question if self._pop else None
        if not question or not question.get("multiple") or not question.get("options"):
            return False
        self._pop.checked.symmetric_difference_update({question["options"][self._pop.selected]["id"]})
        self.band.invalidate()
        return True

    def submit(self):
        if self._view_state != "ready" or self._pending_submission and not self._pending_submission.done():
            return
        if self._pop:
            if not self._is_action_visible():
                self.controller.state.notice = "终端尺寸不足，请放大后确认"
                self.band.invalidate()
                return
            self._pending_submission = self._spawn(self._activate_pop())
        elif self._is_command_open and self._command_candidates and not any(item.name == self.band.buffer.text.strip() for item in self._command_candidates):
            self._complete()
        else:
            self._pending_submission = self._spawn(self.execute(self.band.buffer.text, consume=True))

    def _is_action_visible(self):
        if self.band.width < 20 or self.band.height < 8:
            return False
        if self._pop.question and not self._pop.question.get("options"):
            return True
        rows = pop_text(self._pop, self.band.width, max(1, self.band.content_height - 1)).plain.splitlines()
        return any(row.startswith("› ") for row in rows[:self.band.content_height])

    async def execute(self, text, consume=False):
        self.controller.state.draft = self.band.buffer.text
        session, generation = self.controller.state.session_id, self._pop_generation
        result = await self.controller.execute_command(text)
        if generation != self._pop_generation and result.kind not in {"submitted", "new", "resumed"}:
            return result
        if result.kind != "error" and consume:
            if session == self.controller.state.session_id:
                self.controller.state.draft = ""
            self._load_prompt("")
            self._is_command_open = False
        await self._apply_result(result)
        return result

    async def _apply_result(self, result):
        if result.message:
            self.controller.state.notice = result.message
        if result.kind == "popup":
            if result.payload is None or result.payload.kind == "closed":
                self.close_popup()
            else:
                self._show_pop(result.payload)
        elif result.kind in {"new", "resumed"}:
            self.close_popup(restore=False)
            self._is_command_open = False
            self._load_prompt(self.controller.state.draft)
        elif result.kind in {"submitted", "stopped"}:
            self.close_popup()
        elif result.kind == "quit":
            self.request_close()
        self._changed()

    def _snapshot(self):
        return ViewSnapshot(self.band.buffer.text, self.band.buffer.cursor_position, self.controller.state.session_id)

    def _show_pop(self, data):
        if self._return_view is None:
            self._return_view = self._snapshot()
        if data.kind in {"approval", "question"}:
            self._opening_request = data.details["request_id"]
        self._pop_generation += 1
        cached = self._request_views.pop(self._opening_request, None) if data.kind in {"approval", "question"} else None
        self._pop, draft, cursor = cached if cached else (PopView(data), "", None)
        self._pop.data = data
        self._is_command_open = False
        self._load_prompt(draft, cursor)

    async def open_popup(self, kind, target=None):
        self._pop_generation += 1
        generation = self._pop_generation
        data = await self.controller.open_popup(kind, target)
        if generation == self._pop_generation and self._view_state == "ready":
            self._show_pop(data)
        self.band.invalidate()

    def close_popup(self, restore=True):
        if self._pop and self._pop.data.kind in {"approval", "question"}:
            self._dismissed_requests.add(self._opening_request)
            self._request_views[self._opening_request] = (self._pop, self.band.buffer.text, self.band.buffer.cursor_position)
            if len(self._request_views) > 100:
                self._request_views.pop(next(iter(self._request_views)))
        snapshot = self._return_view
        self._pop_generation += 1
        self._pop = self._return_view = self._parent_pop = None
        self._opening_request = None
        if restore and snapshot and snapshot.session_id == self.controller.state.session_id:
            self._load_prompt(snapshot.draft, snapshot.cursor_position)
            self.controller.state.draft = snapshot.draft
        elif restore and snapshot:
            self._load_prompt(self.controller.state.draft)
        if self._suspended_pop:
            self._pop, self._return_view, draft, cursor, self._parent_pop = self._suspended_pop
            self._suspended_pop = None
            self._load_prompt(draft, cursor)
        if self._is_command_open:
            self._dismissed_command = self.band.buffer.text
            self._is_command_open = False
        self.band.invalidate()

    async def _activate_pop(self):
        view = self._pop
        if view.question:
            await self._answer_question(view)
            return
        if not view.choices:
            return
        item = view.choices[view.selected]
        if view.data.kind == "help":
            self.close_popup()
            self._load_prompt(item.id)
            self._refresh_commands()
            return
        action = "select" if view.selected < len(view.data.items) else item.id
        parent = (view, self.band.buffer.text, self.band.buffer.cursor_position)
        generation = self._pop_generation
        result = await self.controller.perform_popup(action, view.data.target, item.id if action == "select" else None)
        if generation != self._pop_generation and result.kind != "resumed":
            return
        if action == "back" and self._parent_pop and result.kind == "popup" and result.payload:
            self._pop, draft, cursor = self._parent_pop
            self._parent_pop = None
            self._pop.data = result.payload
            self._pop_generation += 1
            self._load_prompt(draft, cursor)
            return
        if action == "select" and result.kind == "popup" and result.payload and result.payload.kind != "closed":
            self._parent_pop = parent
        await self._apply_result(result)

    async def _answer_question(self, view):
        question = view.question
        options = question.get("options", ())
        answer = [option["id"] for option in options if option["id"] in view.checked] if question.get("multiple") else options[view.selected]["id"] if options else self.band.buffer.text
        if not answer:
            self.controller.state.notice = "请先填写或选择答案"
            self.band.invalidate()
            return
        view.answers[question["id"]] = answer
        view.question_index += 1
        view.selected = 0
        view.checked.clear()
        if view.question:
            self._load_prompt("")
            return
        generation = self._pop_generation
        result = await self.controller.perform_popup("answer", view.data.target, view.answers)
        if generation == self._pop_generation:
            if result.kind == "error":
                view.question_index = 0
            await self._apply_result(result)

    def _refresh_pending(self):
        requests = dict(self.controller.state.approvals, **self.controller.state.questions)
        self._dismissed_requests.intersection_update(requests)
        if self._opening_request and self._opening_request not in requests:
            self.close_popup()
        if self._opening_request or self._pop and self._pop.data.kind in {"approval", "question"}:
            return
        request = next((identity for identity in requests if identity not in self._dismissed_requests), None)
        if request:
            self._opening_request = request
            self._spawn(self._open_request(request))

    async def _open_request(self, identity):
        if self._pop:
            self._suspended_pop = (self._pop, self._return_view, self.band.buffer.text, self.band.buffer.cursor_position, self._parent_pop)
            self._pop = self._return_view = self._parent_pop = None
        try:
            await self.open_popup("ask", identity)
        except ApplicationError:
            if self._opening_request == identity:
                self._dismissed_requests.add(identity)
                self.close_popup()
            raise

    def _scroll_details(self, delta):
        if self._pop:
            maximum = max(0, len(pop_detail_lines(self._pop, self.band.width)) - max(1, self.band.content_height // 2))
            self._pop.scroll_y = max(0, min(maximum, self._pop.scroll_y + delta * max(1, self.band.content_height // 2)))
            self.band.invalidate()

    def cancel_turn(self):
        if self._view_state == "ready":
            self._spawn(self.execute("/stop"))

    def request_close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())

    def _begin_close(self):
        self.request_close()

    async def _close(self):
        self._view_state = "closing"
        try:
            await self.controller.close()
            await self.printer.drain()
        except BaseException:
            self.exit_status = 1
        if self.band.application.is_running and not self.band.application.is_done:
            self.band.application.exit(result=self.exit_status)


async def _stop_process(process):
    if process is None or process.returncode is not None:
        return
    process.kill()
    with suppress(ProcessLookupError):
        await process.wait()
