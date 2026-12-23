"""发布命令只装配应用、读取轮次流并转译退出状态。"""

import argparse
import asyncio
import json
import math
import os
import re
import signal
import sys
from pathlib import Path

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.api import MAX_CONTEXT
from dsh_lua.channels.cli.output import Output, OutputError, output_mode
from dsh_lua.host.configuration import disable_team_overlay, read_configuration
from dsh_lua.host.image_input import read_images
from dsh_lua.host.model_http import (
    EFFORTS, bind_tls_trust, make_transport, model_client_timeout, responses_endpoint, tls_verify,
)


_MESSAGES = {
    "invalid_workspace": "工作区不是可访问的目录",
    "invalid_cli_config": "装配文件必须是有效的 JSON 覆盖配置，且不超过 1 MiB",
    "invalid_assembly": "插件装配配置无效，请检查覆盖条目及工具策略",
    "assembly_not_ready": "插件依赖不完整，请检查是否移除了必需提供方",
    "application_service_missing": "装配缺少应用服务，请保留后端应用插件",
    "turn_backend_missing": "装配不支持执行轮次，请保留后端轮次插件",
    "invalid_endpoint": "模型端点必须是 HTTPS 或回环 HTTP 地址",
    "invalid_tls_trust": "额外 TLS 证书必须是可读取的 CA 文件",
    "invalid_model": "请指定有效的模型名称",
    "invalid_max_context": "上下文上限必须是有效的正整数，例如 [128k] 或 [1m]",
    "invalid_max_steps": "模型步骤上限必须是正整数",
    "invalid_max_parallel_tool_calls": "工具并发上限必须是正整数",
    "tool_batch_limit": "本批工具调用超过64项上限",
    "model_step_limit": "已达到本轮模型步骤上限",
    "invalid_effort": "推理档位无效，请检查 EFFORT 或 --effort",
    "invalid_auth_token": "模型访问令牌格式无效",
    "model_not_found": "网关不支持所选模型，请核对模型名称",
    "model_response_incomplete": "模型响应未正常完成",
    "max_tokens": "模型输出已达上限，已保留截断内容",
    "interrupted": "模型响应在传输中中断，已保留截断内容",
    "model_routing_state_invalid": "模型服务返回的会话路由状态无效",
    "invalid_turn_input": "请输入非空提示词和有效的会话标识",
    "invalid_image": "图片必须是可读取的普通 JPEG 或 PNG 文件，且不超过 5 MiB",
    "image_budget_exceeded": "每轮最多八张图片，图片总计不超过 20 MiB",
    "session_not_found": "找不到指定项目内的会话",
    "project_not_found": "找不到指定项目，请检查项目标识和数据目录",
    "project_in_use": "项目正由另一进程执行，请稍后重试",
    "invalid_project_home": "数据目录无效，请检查 DSH_LUA_HOME",
    "invalid_project_id": "项目标识无效",
    "invalid_session_id": "会话标识无效",
    "session_project_mismatch": "会话不属于指定项目",
    "subagent_not_resumable": "子会话不能续聊或作为整树查询的根",
    "invalid_max_bytes": "导出字节上限必须是正整数",
    "export_too_large": "导出内容超过指定字节上限",
    "storage_result_unknown": "无法确认存储操作已完成；请勿自动重试",
    "storage_corrupt": "项目数据损坏，无法完整读取",
    "storage_error": "无法访问项目数据，请检查数据目录",
    "unsupported_storage_version": "项目数据格式不受当前版本支持",
    "invalid_request": "项目、会话或查询参数无效",
    "invalid_storage_path": "数据目录或项目路径不符合安全要求",
    "asset_not_found": "会话引用的附件不存在",
    "asset_integrity_error": "会话附件校验失败，无法完整读取或导出",
    "permission_denied": "没有执行该操作的权限",
    "invalid_permission_mode": "文件权限无效，请选择只读、工作区可写或不限制文件访问",
    "invalid_writable_root": "额外可写目录必须是已存在的物理目录",
    "invalid_approval_policy": "审批策略无效，请选择请求批准或直接拒绝待审操作",
    "invalid_permission_preset": "权限预设无效",
    "permission_configuration_conflict": "权限预设不能与文件权限或审批策略同时指定",
    "sandbox_unavailable": "当前系统无法强制执行所选文件限制，命令未启动",
    "shell_timeout": "命令已超时并停止，下一条命令将使用干净环境",
    "shell_cleanup_failed": "无法确认命令及其资源已全部停止",
    "background_cleanup_failed": "无法确认后台工作已全部停止",
    "host_operation_failed": "无法完成模型传输，请检查端点和模型配置",
    "turn_cancelled": "轮次已取消",
    "application_failed": "应用未能完成操作",
}


def _diagnose(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number <= 0:
        raise argparse.ArgumentTypeError("必须是正整数")
    return number


def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        seconds = 0
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("期限必须是有限正数")
    return seconds


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dsh-lua", description="运行智能体并查看会话历史")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="在工作区运行一轮")
    run.add_argument("--workspace", type=Path, required=True, help="工作区目录")
    run.add_argument("--config", type=Path, help="显式 JSON 插件装配覆盖文件")
    run.add_argument("--disable-team-mode", action="store_true", help="关闭团队模式，已存开启的会话也关掉")
    run.add_argument("--tls-trust", type=Path, default=None, help="额外 TLS CA 文件，覆盖 DSH_TLS_TRUST")
    run.add_argument("--model", default=os.environ.get("MODEL"), help="模型名称，可附加上下文上限（如 [128k]），默认读取 MODEL")
    run.add_argument("--effort", choices=EFFORTS, default=os.environ.get("EFFORT"), help="推理档位，默认读取 EFFORT")
    run.add_argument("--session", help="已有会话标识")
    run.add_argument("--image", type=Path, action="append", default=[], help="随提示词提交的本地 JPEG／PNG，可重复指定")
    run.add_argument("--permission-mode", choices=("read-only", "workspace-write", "danger-full-access"),
                     help="文件权限：只读、工作区可写或不限制文件访问；默认只读")
    run.add_argument("--extra-writable-dir", type=Path, action="append", default=[],
                     help="可写档额外允许写入的目录，可重复指定")
    run.add_argument("--approval-policy", choices=("ask", "never"),
                     help="待审操作：请求批准或直接拒绝；默认请求批准。没有答复管道时立即拒绝")
    run.add_argument("--reply-fd", type=int, default=None, help="从该文件描述符读一行 JSON 答复，不读终端")
    run.add_argument("--permission-preset", choices=("workspace-write", "danger-full-access"),
                     help="权限预设，不能与文件权限或审批策略同时指定")
    run.add_argument("--format", choices=("text", "jsonl"), default="text", help="输出格式")
    run.add_argument("--max-steps", type=_positive_int, default=None, help="本轮模型步骤上限；省略则不限制")
    run.add_argument("--max-parallel-tool-calls", type=_positive_int, default=None,
                     help="只读工具并发上限，默认10；可通过 DSH_MAX_PARALLEL_TOOL_CALLS 设置")
    run.add_argument("--write-timeout", type=_positive_seconds, default=5.0, help="单次写出期限（秒）")
    run.add_argument("prompt", help="本轮提示词")
    history = commands.add_parser("history", help="查看已提交的会话历史，无需模型配置")
    queries = history.add_subparsers(dest="history_command", required=True)
    listing = queries.add_parser("list", help="列出项目内的根会话与子会话")
    showing = queries.add_parser("show", help="查看会话事实或完整会话树")
    exporting = commands.add_parser("export", help="将完整会话树和附件导出至项目私有目录")
    for query in (listing, showing, exporting):
        query.add_argument("--project", required=True, help="历史所属项目标识")
        query.add_argument("--format", choices=("text", "jsonl"), default="text", help="输出格式")
        query.add_argument("--write-timeout", type=_positive_seconds, default=5.0, help="单次写出期限（秒）")
    showing.add_argument("--session", required=True, help="根会话或子会话标识")
    showing.add_argument("--tree", action="store_true", help="按根会话查看整树事实")
    exporting.add_argument("--session", required=True, help="待导出根会话标识")
    exporting.add_argument("--max-bytes", required=True, type=_positive_int, help="含附件的导出字节上限")
    return parser


def _project_home() -> Path:
    home = os.environ.get("DSH_LUA_HOME", "~/.dsh-lua")
    if not home.strip() or "\x00" in home:
        raise ApplicationError("invalid_project_home")
    try:
        return Path(home).expanduser()
    except RuntimeError:
        raise ApplicationError("invalid_project_home") from None


def _parse_model(value: str | None) -> tuple[str, int | None]:
    if not value or not (name := value.strip()):
        raise ApplicationError("invalid_model")
    if "[" not in name and "]" not in name:
        return name, None
    suffix = re.fullmatch(r"([^\[\]]+)\[([0-9]+)([kKmM]?)\]", name)
    if suffix is None or not (name := suffix[1].strip()):
        raise ApplicationError("invalid_max_context")
    digits = suffix[2].lstrip("0")
    if not digits or len(digits) > 19:
        raise ApplicationError("invalid_max_context")
    multiplier = {"": 1, "k": 1_000, "m": 1_000_000}[suffix[3].lower()]
    limit = int(digits) * multiplier
    if limit > MAX_CONTEXT:
        raise ApplicationError("invalid_max_context")
    return name, limit


def _validate(args) -> None:
    if not args.workspace.is_dir():
        raise ApplicationError("invalid_workspace")
    args.endpoint = responses_endpoint(os.environ.get("DSH_BASE_URL"))
    args.api_key = os.environ.get("DSH_API_KEY")
    args.model, args.max_context = _parse_model(args.model)
    if args.max_steps is None and (raw := os.environ.get("DSH_MAX_STEPS")) is not None:
        try:
            args.max_steps = _positive_int(raw)
        except argparse.ArgumentTypeError as error:
            raise ApplicationError("invalid_max_steps") from error
    if args.max_parallel_tool_calls is None:
        try:
            args.max_parallel_tool_calls = _positive_int(os.environ.get("DSH_MAX_PARALLEL_TOOL_CALLS", "10"))
        except argparse.ArgumentTypeError as error:
            raise ApplicationError("invalid_max_parallel_tool_calls") from error
    if args.max_parallel_tool_calls > MAX_CONTEXT:
        raise ApplicationError("invalid_max_parallel_tool_calls")
    if args.effort is not None and args.effort not in EFFORTS:
        raise ApplicationError("invalid_effort")
    bind_tls_trust(args.tls_trust)


async def _cancel_on_interrupt(interrupted, app, handle) -> None:
    await interrupted.wait()
    await app.invoke("stop_tree", {"session_id": handle.session_id})


class ReplyInbox:
    """按请求标识收集答复行。管道关闭时未等到的请求得到空答复。"""

    def __init__(self, stream):
        self._stream = stream
        self._ready = {}
        self._waiting = {}
        self._closed = False
        self._task = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, fd):
        if type(fd) is not int or fd < 0:
            raise ApplicationError("invalid_request")
        try:
            pipe = os.fdopen(fd, "rb", buffering=0)
        except OSError:
            raise ApplicationError("invalid_request") from None
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        await asyncio.get_running_loop().connect_read_pipe(lambda: protocol, pipe)
        return cls(reader)

    async def _read(self):
        try:
            while line := await self._stream.readline():
                try:
                    payload = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(payload, dict) or not isinstance(payload.get("request_id"), str):
                    continue
                request_id = payload["request_id"]
                waiter = self._waiting.pop(request_id, None)
                if waiter is not None and not waiter.done():
                    waiter.set_result(payload)
                else:
                    self._ready[request_id] = payload
        finally:
            self._closed = True
            for waiter in self._waiting.values():
                if not waiter.done():
                    waiter.set_result(None)

    async def take(self, request_id):
        if request_id in self._ready:
            return self._ready.pop(request_id)
        if self._closed:
            return None
        waiter = asyncio.get_running_loop().create_future()
        self._waiting[request_id] = waiter
        return await waiter

    async def close(self):
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)


async def _emit(output, handle, frame):
    is_initial = frame.get("turn_id") == handle.turn_id
    if frame["kind"] == "accepted" and not is_initial:
        frame = {**frame, "kind": "turn_accepted"}
    if output.format == "text" and frame.get("session_id") != handle.session_id:
        return
    await output.frame(frame)


async def _expire_question(app, request_id):
    try:
        await app.invoke("dismiss_question", {"request_id": request_id})
    except ApplicationError:
        return


async def _answer(app, frame, inbox):
    request_id = frame.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        return
    if frame["kind"] == "approval_requested":
        decision = "deny"
        if inbox is not None:
            payload = await inbox.take(request_id)
            if isinstance(payload, dict) and payload.get("decision") in {"allow", "deny"}:
                decision = payload["decision"]
        await app.respond_approval(request_id, decision)
        return
    if frame["kind"] != "question_requested":
        return
    answers = None
    if inbox is not None:
        payload = await inbox.take(request_id)
        if isinstance(payload, dict) and isinstance(payload.get("answers"), dict):
            answers = payload["answers"]
    if answers is not None:
        try:
            if await app.invoke("respond_question", {"request_id": request_id, "answers": answers}) is True:
                return
        except ApplicationError:
            pass
    await _expire_question(app, request_id)


async def _observe(app, handle, output, interrupted, inbox):
    cancel = asyncio.create_task(_cancel_on_interrupt(interrupted, app, handle))
    try:
        cursor = 0
        while True:
            page = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": cursor})
            cursor = page["cursor"]
            for frame in page["events"]:
                if frame["kind"] in {"approval_requested", "question_requested"} and inbox is not None:
                    await _emit(output, handle, frame)
                    await _answer(app, frame, inbox)
                    continue
                if frame["kind"] in {"approval_requested", "question_requested"}:
                    await _answer(app, frame, None)
                await _emit(output, handle, frame)
            if page["is_settled"]:
                break
        result = await app.invoke("wait", {"session_id": handle.session_id})
        if interrupted.is_set() and result["state"] != "failed":
            result = {**result, "state": "cancelled", "code": "turn_cancelled"}
        return result
    finally:
        cancel.cancel()
        await asyncio.gather(cancel, return_exceptions=True)


async def _turn(args, client, output, interrupted):
    result = None
    inbox = None
    try:
        if args.reply_fd is not None:
            inbox = await ReplyInbox.open(args.reply_fd)
        transport = make_transport(client, args.endpoint, args.model, args.api_key, effort=args.effort)
        spec = ApplicationSpec(model_transport=transport, workspace=args.workspace.resolve(),
                               project_home=_project_home(),
                               permission_mode=args.permission_mode, approval_policy=args.approval_policy,
                               permission_preset=args.permission_preset, max_context=args.max_context,
                               max_steps=args.max_steps, max_parallel_tool_calls=args.max_parallel_tool_calls,
                               extra_writable_dirs=tuple(args.extra_writable_dir),
                               **args.assembly)
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput(prompt=args.prompt, session_id=args.session, images=args.image_inputs))
            result = await _observe(app, handle, output, interrupted, inbox)
    except (ApplicationError, ExceptionGroup) as error:
        code = error.code if isinstance(error, ApplicationError) else "application_failed"
        if result is not None:
            return {**result, "cleanup_code": code}, 1
        return {"state": "failed", "code": code}, 2 if code in _INPUT_ERRORS else 1
    finally:
        if inbox is not None:
            await inbox.close()
    return result, {"succeeded": 0, "failed": 1, "cancelled": 130}[result["state"]]


_INPUT_ERRORS = {"invalid_turn_input", "invalid_value", "invalid_workspace", "session_not_found",
                 "invalid_cli_config", "invalid_assembly", "assembly_not_ready",
                 "application_service_missing", "turn_backend_missing",
                 "invalid_auth_token", "invalid_max_steps", "invalid_max_parallel_tool_calls",
                 "invalid_project_home", "invalid_project_id", "invalid_session_id", "invalid_max_bytes",
                 "invalid_request", "invalid_storage_path", "invalid_permission_mode",
                 "invalid_writable_root",
                 "invalid_approval_policy", "invalid_permission_preset", "permission_configuration_conflict",
                 "project_not_found", "project_in_use", "session_project_mismatch", "subagent_not_resumable"}


async def _tree_history(app, args):
    events, cursor = [], 0
    while True:
        page = await app.invoke("read_tree_events", {
            "project_id": args.project, "root_session_id": args.session,
            "after_event_id": cursor, "limit": 1000,
        })
        if not page["events"]:
            return {**page, "project_id": args.project, "root_session_id": args.session, "events": events}
        events.extend(page["events"])
        cursor = page["next_after_event_id"]


async def _query(app, args):
    payload = {"project_id": args.project}
    if args.command == "export":
        return await app.invoke("export_transcript", {
            **payload, "root_session_id": args.session, "max_bytes": args.max_bytes,
        })
    if args.history_command == "list":
        return await app.invoke("list_sessions", payload)
    if args.tree:
        return await _tree_history(app, args)
    return await app.invoke("read_session", {**payload, "session_id": args.session})


def _export_failure_details(args, error):
    if args.command != "export" or not isinstance(error, ApplicationError) or error.code != "storage_result_unknown":
        return {}
    details = error.details
    if not isinstance(details, dict) or not isinstance(details.get("path"), str):
        return {}
    if any(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is None for value in (args.project, args.session)):
        return {}
    try:
        path = Path(details["path"]).resolve()
        expected = (_project_home().resolve() / "projects" / args.project / "agent-transcripts" / args.session)
        if expected.resolve() == expected and path.parent == expected:
            return {"path": str(path)}
    except (OSError, ValueError, RuntimeError):
        pass
    return {}


async def _history(args, output) -> int:
    result = None
    try:
        async with open_application(ApplicationSpec(profile="history", project_home=_project_home())) as app:
            value = await _query(app, args)
            result = {"state": "succeeded", **value}
    except (ApplicationError, ExceptionGroup) as error:
        code = error.code if isinstance(error, ApplicationError) else "application_failed"
        _diagnose(_MESSAGES.get(code, _MESSAGES["application_failed"]))
        result = {"state": "failed", "code": code, **_export_failure_details(args, error)} if result is None else {
            **result, "state": "failed", "code": code, "cleanup_code": code,
        }
        await output.result(result)
        return 2 if code in _INPUT_ERRORS else 1
    status = 0 if result["state"] == "succeeded" else 1
    if status:
        _diagnose(_MESSAGES.get(result.get("code"), _MESSAGES["application_failed"]))
    if output.format == "text":
        await output._write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    else:
        await output.result(result)
    return status


async def _run(args, output) -> int:
    try:
        _validate(args)
        args.assembly = read_configuration(args.config)
        if args.disable_team_mode:
            args.assembly = disable_team_overlay(args.assembly)
        args.image_inputs = read_images(args.image)
    except ApplicationError as error:
        _diagnose(_MESSAGES[error.code])
        await output.result({"state": "failed", "code": error.code})
        return 2
    try:
        import httpx
    except ModuleNotFoundError as error:
        if error.name != "httpx":
            raise
        _diagnose("请安装 dsh-lua[cli] 后运行命令")
        await output.result({"state": "failed", "code": "cli_dependency_missing"})
        return 2

    interrupted = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, interrupted.set)
    try:
        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=model_client_timeout(), verify=tls_verify(),
        ) as client:
            result, status = await _turn(args, client, output, interrupted)
        if status != 0:
            code = result.get("cleanup_code", result["code"])
            _diagnose(_MESSAGES.get(code, _MESSAGES["application_failed"]))
        await output.result(result)
        return status
    finally:
        loop.remove_signal_handler(signal.SIGINT)


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    if os.name != "posix":
        _diagnose("当前命令仅支持 POSIX 终端")
        return 2
    try:
        with output_mode(1):
            command = _run if args.command == "run" else _history
            return asyncio.run(command(args, Output(args.format, args.write_timeout)))
    except OutputError as error:
        _diagnose(str(error))
        return 1
    except KeyboardInterrupt:
        return 130
    except OSError:
        _diagnose("无法访问命令所需资源")
        return 1
