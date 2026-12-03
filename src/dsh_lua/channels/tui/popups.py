"""业务Pop的安全公开数据，不保存执行对象或连接凭据。"""

from collections import OrderedDict
from dataclasses import dataclass, field
import json
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from dsh_lua import ApplicationError
from dsh_lua.channels.tui.commands import COMMANDS, CommandResult
from dsh_lua.channels.tui.state import TuiState
from dsh_lua.channels.tui.content import public_text, public_value


@dataclass(frozen=True, slots=True)
class PopItem:
    id: str
    label: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class PopData:
    kind: str
    title: str
    items: tuple[PopItem, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)
    target: Any = None


_NON_RESIDENT = {"agent_not_found", "session_not_found", "jobs_unavailable"}
_NO_QUESTIONS = {"unknown_application_operation", "questions_unavailable"}


class PopupManager:
    """查询缓存与明确意图绑定；不恢复Agent、不消费模型输出游标。"""

    def __init__(self, controller):
        self.controller = controller
        self._bindings = OrderedDict()
        self._history = OrderedDict()
        self._history_selected = None
        self._job_views = OrderedDict()

    @property
    def app(self):
        return self.controller.app

    def _popup(self, kind, title, *, items=(), lines=(), actions=(), data=None, extra=None):
        token = uuid4().hex
        binding = dict(data or {}, kind=kind)
        self._bindings[token] = binding
        while len(self._bindings) > 128:
            self._bindings.popitem(last=False)
        details = {"lines": tuple(public_text(line) for line in lines), "actions": tuple(actions)}
        details.update(extra or {})
        return PopData(kind, title, tuple(items), details, MappingProxyType({"token": token}))

    def _binding(self, target):
        token = target.get("token") if hasattr(target, "get") else None
        binding = self._bindings.get(token) if isinstance(token, str) else None
        if binding is None:
            raise ApplicationError("popup_target_expired")
        return token, binding

    async def open(self, kind, target=None):
        state = self.controller.state
        scope = {"session_id": state.session_id, "root_session_id": state.root_session_id,
                 "is_child": state.is_child, "is_history": state.is_history}
        if kind == "help":
            return self._help()
        if kind in {"quit", "quit_confirm"}:
            return self._popup("quit_confirm", "确认退出", lines=("退出将关闭本应用拥有的执行、后台任务与资源", "返回不会停止任何执行"),
                               actions=(PopItem("cancel", "继续对话"), PopItem("confirm", "确认退出")), data=scope)
        if kind == "tasks":
            return await self._tasks(scope, target)
        if kind == "agents":
            return await self._agents(scope, target)
        if kind == "ask":
            return await self._ask(scope, target)
        if kind == "history":
            return await self._history_popup(target)
        if kind == "resume":
            return await self._resume_popup()
        raise ApplicationError("unknown_popup")

    def _help(self):
        items = [PopItem(command.name, command.name + (" " + command.parameters if command.parameters else ""),
                         f"{command.description} · {self.controller.command_availability(command.name)}")
                 for command in COMMANDS]
        return self._popup("help", "命令帮助", items=items, lines=("选择只回填命令；再次明确提交才执行", "Tab补全 · Esc返回 · //转义为普通文本"))

    async def _live_agents(self, scope):
        if scope["is_history"] or not scope["root_session_id"]:
            return []
        try:
            return (await self.app.invoke("list_agents", {"session_id": scope["root_session_id"]}))["agents"]
        except ApplicationError as error:
            if error.code not in _NON_RESIDENT:
                raise
            return []

    async def _tasks(self, scope, target=None):
        agents = await self._live_agents(scope)
        owners = [agent["session_id"] for agent in agents
                  if not scope["is_child"] or agent["session_id"] == scope["session_id"]]
        jobs = []
        for owner in owners:
            page = await self.app.invoke("job_list", {"session_id": owner})
            jobs.extend(dict(job, owner=owner) for job in page["jobs"])
        if target is not None:
            selected = self._unique(jobs, target, ("job_id",))
            return await self._job_detail(scope, selected)
        items = [PopItem(job["job_id"], public_text(f"{job['label']} · {job['status']}"),
                         public_text(f"所有者 {job['owner']} · {job['job_id']}")) for job in jobs]
        message = "任务属于本应用的实际所有者；查看不改变模型读取位置" if jobs else "没有本进程的活任务；历史记录不代表仍在运行"
        return self._popup("tasks", "后台任务", items=items, lines=(message,), data={"scope": scope, "jobs": jobs})

    async def _job_detail(self, scope, job):
        key = job["owner"], job["job_id"]
        view = self._job_views.setdefault(key, {"offsets": {}, "lines": []})
        self._job_views.move_to_end(key)
        while len(self._job_views) > 32:
            self._job_views.popitem(last=False)
        page = await self.app.invoke("job_observe", {"session_id": key[0], "job_id": key[1], **view["offsets"]})
        for channel in ("stdout", "stderr", "log"):
            output = page.get(channel, {})
            if output.get("is_truncated"):
                view["lines"].append(f"{channel}：输出已截断，起点 {output.get('from_offset', '未知')}")
            if output.get("text"):
                view["lines"].append(f"{channel}：{public_text(output['text'])}")
            if "next_offset" in output:
                view["offsets"][channel + "_offset"] = output["next_offset"]
        view["lines"] = "\n".join(view["lines"])[-32768:].splitlines()[-100:]
        lines = [f"所有者 {key[0]}", f"任务 {key[1]} · {page['status']}", *view["lines"]]
        actions = [PopItem("refresh", "刷新输出"), PopItem("back", "返回任务列表")]
        if page["status"] == "running":
            actions.append(PopItem("stop", "停止此任务"))
        return self._popup("task_detail", "任务详情", lines=lines, actions=actions, data={"scope": scope, "job": job})

    @staticmethod
    def _unique(items, target, fields):
        matches = [item for item in items if any(item.get(field) == target for field in fields)]
        if len(matches) != 1:
            raise ApplicationError("target_ambiguous" if matches else "target_not_found")
        return matches[0]

    async def _agents(self, scope, target=None):
        agents = await self._live_agents(scope)
        is_live = bool(agents)
        if not agents:
            headers = await self.controller.sessions()
            agents = [dict(header, state="非实时") for header in headers
                      if header["root_session_id"] == scope["root_session_id"]]
        if target is not None:
            agent = self._unique(agents, target, ("session_id", "name"))
            return await self._agent_detail(scope, agent, is_live)
        items = [PopItem(agent["session_id"], public_text(f"{'子' if agent.get('depth', 0) else '根'} {agent.get('name', 'lead')} · {agent['state']}"),
                         public_text(agent["session_id"])) for agent in agents]
        return self._popup("agents", "Agents状态", items=items, lines=("仅查看，不发送消息或唤醒执行", "实时快照" if is_live else "非实时：仅显示已有创建关系"),
                           data={"scope": scope, "agents": agents, "is_live": is_live})

    async def _agent_detail(self, scope, agent, is_live):
        page = await self.app.invoke("read_events", {"project_id": self.controller.project_id,
                                                     "session_id": agent["session_id"], "limit": 100})
        projection = TuiState()
        projection.select(agent["session_id"])
        for event in page["events"]:
            projection.apply(event)
        lines = [f"{key}：{agent[key]}" for key in ("name", "session_id", "root_session_id", "parent_session_id", "turn_id", "run_id", "state") if agent.get(key) is not None]
        lines.extend(("实时快照" if is_live else "非实时", projection.transcript(), projection.work_status()))
        return self._popup("agent_detail", "Agent详情", lines=lines, actions=(PopItem("back", "返回Agents列表"),), data={"scope": scope})

    async def _ask(self, scope, target=None):
        known = dict(self.controller._pending_approvals, **self.controller.state.approvals)
        approvals = []
        for request_id in known:
            request = await self.app.get_approval(request_id)
            if request and request.get("state") == "pending":
                approvals.append(request)
        questions, question_notice = await self._questions(scope)
        requests = [("approval", item) for item in approvals] + [("question", item) for item in questions]
        if target is not None:
            matches = [(group, item) for group, item in requests if item["request_id"] == target]
            if len(matches) != 1:
                raise ApplicationError("request_expired")
            return await self._request_detail(scope, *matches[0])
        items = [PopItem(item["request_id"], public_text(f"{'工具确认' if group == 'approval' else '问题回答'} · {item.get('operation', item['request_id'])}"),
                         public_text(f"来源 {item.get('session_id', '')}/{item.get('turn_id', '')}")) for group, item in requests]
        return self._popup("ask", "待答复中心", items=items, lines=(f"工具确认：{len(approvals)} 项待答复", question_notice, "隐藏不会答复；工具确认默认拒绝"),
                           data={"scope": scope, "requests": requests})

    async def _questions(self, scope):
        owners = set(self.controller._observers)
        if scope["root_session_id"]:
            owners.add(scope["root_session_id"])
        if scope["is_history"] or not owners:
            return [], "问题回答：当前未选择活会话"
        questions = {}
        is_supported = True
        for owner in sorted(owners):
            try:
                page = await self.app.invoke("list_questions", {"session_id": owner})
                questions.update((item["request_id"], item) for item in page["questions"])
            except ApplicationError as error:
                if error.code not in _NO_QUESTIONS | _NON_RESIDENT:
                    raise
                is_supported = False
        notice = f"问题回答：{len(questions)} 项待答复" if is_supported else "问题回答：当前后端不支持或部分会话未驻留"
        return list(questions.values()), notice

    async def _request_detail(self, scope, group, request):
        extra = {"request_id": request["request_id"], "session_id": request.get("session_id")}
        if group == "approval":
            arguments = json.dumps(public_value(request.get("arguments", {})), ensure_ascii=False, separators=(", ", ": "))
            lines = [f"工具：{request.get('operation', '工具操作')}", f"参数：{arguments}"]
            actions = (PopItem("deny", "拒绝"), PopItem("allow", "允许一次"), PopItem("back", "返回待答复中心"))
        else:
            extra["questions"] = public_value(request.get("questions", []))
            lines = [f"问题：{question.get('prompt', '')}" for question in request.get("questions", [])]
            actions = (PopItem("answer", "提交回答"), PopItem("back", "返回待答复中心"))
        labels = (("session_id", "来源"), ("request_id", "请求"), ("turn_id", "轮次"), ("call_id", "调用"))
        lines.extend(f"{label}：{str(request[key])[:12] if key == 'session_id' else request[key]}"
                     for key, label in labels if request.get(key) is not None)
        lines.append("状态：等待答复" if request.get("state") == "pending" else "状态：已失效")
        return self._popup(group, "工具确认" if group == "approval" else "问题回答", lines=lines, actions=actions,
                           data={"scope": scope, "request_id": request["request_id"], "session_id": request.get("session_id")}, extra=extra)

    async def _resume_popup(self):
        if self.controller.state.is_history:
            raise ApplicationError("history_read_only")
        headers = [header for header in await self.controller.sessions() if not header.get("depth", 0)]
        headers.sort(key=lambda header: (header.get("created_at", ""), header["session_id"]), reverse=True)
        items = [await self._resume_item(header) for header in headers]
        message = "选择要继续的对话；发送新消息前不会执行" if items else "没有可继续的会话；使用 /new 开始新对话"
        return self._popup("resume", "继续对话", items=items, lines=(message,), data={"headers": headers})

    async def _resume_item(self, header):
        session = header["session_id"]
        page = await self.app.invoke("read_events", {"project_id": self.controller.project_id, "session_id": session, "limit": 20})
        prompt = next((event["text"] for event in page["events"] if event["kind"] == "input" and isinstance(event.get("text"), str)), "")
        label = public_text(header.get("name") or prompt or "未命名对话").replace("\n", " ")
        label = label[:80] + ("…" if len(label) > 80 else "")
        created = header.get("created_at", "").replace("T", " ")[:16]
        return PopItem(session, label, public_text(f"{created} · {session[:8]}"))

    async def _history_popup(self, target=None):
        if target == "--next":
            if self._history_selected is None:
                raise ApplicationError("history_preview_required")
            return await self._history_detail(self._history_selected, is_next=True)
        headers = await self.controller.sessions()
        if target is not None:
            header = self._unique(headers, target, ("session_id",))
            self._history_selected = header
            return await self._history_detail(header)
        headers = sorted(headers, key=lambda item: (item["root_session_id"], item.get("depth", 0), item["session_id"]))
        items = [PopItem(header["session_id"], public_text(f"{'子' if header.get('depth', 0) else '根'} {header.get('name', '')} {header['session_id']}"),
                         public_text(f"所属根 {header['root_session_id']}")) for header in headers]
        return self._popup("history", "项目历史", items=items, lines=("选择先预览；明确查看或继续才切换主视图",), data={"headers": headers})

    async def _history_detail(self, header, is_next=False):
        session = header["session_id"]
        projection = self._history.get(session)
        if projection is None:
            projection = TuiState()
            projection.select(session, root_session_id=header["root_session_id"], is_child=header.get("depth", 0) > 0)
            self._history[session] = projection
        self._history.move_to_end(session)
        while len(self._history) > 4:
            self._history.popitem(last=False)
        if not projection.events or is_next:
            operation = "read_events" if projection.is_child else "read_tree_events"
            key, cursor = ("session_id", "after_seq") if projection.is_child else ("root_session_id", "after_event_id")
            page = await self.app.invoke(operation, {"project_id": self.controller.project_id, key: session, cursor: projection.history_cursor, "limit": 100})
            for event in page["events"]:
                projection.apply(event)
            projection.history_cursor = max(projection.history_cursor, page["next_" + cursor])
        actions = [PopItem("view", "查看此记录"), PopItem("next", "下一页"), PopItem("back", "返回历史列表")]
        reason = "子会话只读，不支持继续" if projection.is_child else "只读模式不支持继续" if self.controller.state.is_history else "继续只切换输入；提交文本后才执行"
        if not projection.is_child and not self.controller.state.is_history:
            actions.insert(1, PopItem("continue", "继续此根会话"))
        return self._popup("history_detail", "历史预览", lines=(f"会话 {session}", reason, projection.transcript()), actions=actions, data={"header": header})

    async def perform(self, action, target, payload=None):
        token, binding = self._binding(target)
        kind = binding["kind"]
        if action == "select" and kind == "resume":
            header = self._unique(binding["headers"], payload, ("session_id",))
            return await self.controller.resume_session(header["session_id"])
        if action == "select":
            return CommandResult("popup", await self._select(binding, payload))
        if action == "back":
            return CommandResult("popup", await self._back(binding))
        if kind == "quit_confirm" and action == "cancel":
            self._bindings.pop(token)
            return CommandResult("popup", PopData("closed", "继续对话"), "已取消退出")
        if kind == "quit_confirm" and action == "confirm":
            self._bindings.pop(token)
            await self.controller.close()
            return CommandResult("quit", message="资源已释放")
        if kind in {"task_detail", "task_stop_confirm"}:
            return await self._task_action(token, binding, action)
        if kind == "history_detail":
            return await self._history_action(binding, action)
        if kind in {"approval", "question"}:
            return await self._request_action(token, binding, action, payload)
        raise ApplicationError("popup_action_unavailable")

    async def _select(self, binding, selected):
        kind = binding["kind"]
        if kind == "tasks":
            return await self._job_detail(binding["scope"], self._unique(binding["jobs"], selected, ("job_id",)))
        if kind == "agents":
            return await self._agent_detail(binding["scope"], self._unique(binding["agents"], selected, ("session_id",)), binding["is_live"])
        if kind == "ask":
            matches = [(group, item) for group, item in binding["requests"] if item["request_id"] == selected]
            if len(matches) != 1:
                raise ApplicationError("request_expired")
            group, request = matches[0]
            fresh = await self._get_request(group, request)
            if not fresh or fresh.get("state") != "pending":
                raise ApplicationError("request_expired")
            return await self._request_detail(binding["scope"], group, fresh)
        if kind == "history":
            header = self._unique(binding["headers"], selected, ("session_id",))
            self._history_selected = header
            return await self._history_detail(header)
        raise ApplicationError("popup_action_unavailable")

    async def _back(self, binding):
        kind = binding["kind"]
        if kind in {"task_detail", "task_stop_confirm"}:
            return await self._tasks(binding["scope"])
        if kind == "agent_detail":
            return await self._agents(binding["scope"])
        if kind in {"approval", "question"}:
            return await self._ask(binding["scope"])
        if kind == "history_detail":
            return await self._history_popup()
        raise ApplicationError("popup_action_unavailable")

    async def _task_action(self, token, binding, action):
        job = binding["job"]
        if binding["kind"] == "task_detail" and action == "refresh":
            return CommandResult("popup", await self._job_detail(binding["scope"], job))
        if binding["kind"] == "task_detail" and action == "stop":
            popup = self._popup("task_stop_confirm", "确认停止此任务", lines=(f"所有者 {job['owner']}", f"任务 {job['job_id']}", "只停止此任务，不停止其他任务或轮次"),
                                actions=(PopItem("confirm", "确认停止"), PopItem("back", "返回")), data={"scope": binding["scope"], "job": job})
            return CommandResult("popup", popup)
        if binding["kind"] == "task_stop_confirm" and action == "confirm":
            self._bindings.pop(token)
            result = await self.app.invoke("job_kill", {"session_id": job["owner"], "job_id": job["job_id"]})
            return CommandResult("stopped", public_value(result), "已请求停止此任务，等待真实终态")
        raise ApplicationError("popup_action_unavailable")

    async def _history_action(self, binding, action):
        header = binding["header"]
        if action == "next":
            self._history_selected = header
            return CommandResult("popup", await self._history_detail(header, is_next=True))
        if action not in {"view", "continue"}:
            raise ApplicationError("popup_action_unavailable")
        if action == "continue" and (header.get("depth", 0) > 0 or self.controller.state.is_history):
            raise ApplicationError("child_history_read_only" if header.get("depth", 0) > 0 else "history_read_only")
        if self.controller._is_submitting or self.controller._closing:
            raise ApplicationError("application_busy")
        if action == "continue":
            result = await self.controller.resume_session(header["session_id"])
            if result.kind == "error":
                return result
        else:
            await self.controller.select(header["session_id"])
        if self.controller.state.session_id != header["session_id"]:
            raise ApplicationError("view_superseded")
        self.controller._is_viewing_history = action == "view"
        self.controller.changed()
        return CommandResult("popup", PopData("closed", "已完成"), "已切换查看记录" if action == "view" else "已准备继续；提交文本后才执行")

    async def _get_request(self, group, request):
        if group == "approval":
            return await self.app.get_approval(request["request_id"])
        return await self.app.invoke("get_question", {"request_id": request["request_id"]})

    async def _request_action(self, token, binding, action, payload):
        group = binding["kind"]
        if (group == "approval" and action not in {"allow", "deny"}) or (group == "question" and action != "answer"):
            raise ApplicationError("popup_action_unavailable")
        request = await self._get_request(group, binding)
        if not request or request.get("state") != "pending":
            raise ApplicationError("request_expired")
        if binding.get("is_answering"):
            raise ApplicationError("request_answer_in_progress")
        binding["is_answering"] = True
        try:
            if group == "approval":
                accepted = await self.controller.respond(binding["request_id"], action)
            else:
                accepted = await self.app.invoke("respond_question", {"request_id": binding["request_id"], "answers": payload})
        except BaseException:
            binding.pop("is_answering", None)
            raise
        self._bindings.pop(token, None)
        return CommandResult("popup", PopData("closed", "已答复"), "已答复") if accepted else CommandResult("error", message="该请求已失效")
