"""发布命令只装配应用、读取轮次流并转译退出状态。"""

import argparse
import asyncio
import math
import os
import re
import signal
import sys
from pathlib import Path

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application
from dsh_lua.api import MAX_CONTEXT
from dsh_lua.channels.cli.output import Output, OutputError, output_mode
from dsh_lua.host.image_input import read_images
from dsh_lua.host.model_http import EFFORTS, make_transport, responses_endpoint


_MESSAGES = {
    "invalid_workspace": "工作区不是可访问的目录",
    "invalid_endpoint": "模型端点必须是 HTTPS 或回环 HTTP 地址",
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
    "invalid_turn_input": "请输入非空提示词和有效的会话标识",
    "invalid_image": "图片必须是可读取的普通 JPEG 或 PNG 文件，且不超过 5 MiB",
    "image_budget_exceeded": "每轮最多八张图片，图片总计不超过 20 MiB",
    "session_not_found": "找不到会话；当前版本不支持跨进程恢复",
    "permission_denied": "没有执行该操作的权限",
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
    parser = argparse.ArgumentParser(prog="dsh-lua", description="运行一个 Lua 智能体轮次")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="在工作区运行一轮")
    run.add_argument("--workspace", type=Path, required=True, help="工作区目录")
    run.add_argument("--model", default=os.environ.get("MODEL"), help="模型名称，可附加上下文上限（如 [128k]），默认读取 MODEL")
    run.add_argument("--effort", choices=EFFORTS, default=os.environ.get("EFFORT"), help="推理档位，默认读取 EFFORT")
    run.add_argument("--session", help="已有会话标识")
    run.add_argument("--image", type=Path, action="append", default=[], help="随提示词提交的本地 JPEG／PNG，可重复指定")
    run.add_argument("--permission-mode", choices=("read-only", "workspace-write"), default="read-only",
                     help="工作区权限：只读，或允许新建和按摘要编辑文本文件")
    run.add_argument("--format", choices=("text", "jsonl"), default="text", help="输出格式")
    run.add_argument("--max-steps", type=_positive_int, default=None, help="本轮模型步骤上限；省略则不限制")
    run.add_argument("--max-parallel-tool-calls", type=_positive_int, default=None,
                     help="只读工具并发上限，默认10；可通过 DSH_MAX_PARALLEL_TOOL_CALLS 设置")
    run.add_argument("--write-timeout", type=_positive_seconds, default=5.0, help="单次写出期限（秒）")
    run.add_argument("prompt", help="本轮提示词")
    return parser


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


async def _cancel_on_interrupt(interrupted, app, handle) -> None:
    await interrupted.wait()
    await app.invoke("stop_tree", {"session_id": handle.session_id})


async def _observe(app, handle, output, interrupted):
    cancel = asyncio.create_task(_cancel_on_interrupt(interrupted, app, handle))
    try:
        cursor = 0
        while True:
            page = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": cursor})
            cursor = page["cursor"]
            for frame in page["events"]:
                if frame["kind"] == "approval_requested":
                    await app.respond_approval(frame["request_id"], "deny")
                is_initial = frame.get("turn_id") == handle.turn_id
                if frame["kind"] == "accepted" and not is_initial:
                    frame = {**frame, "kind": "turn_accepted"}
                if output.format == "text" and frame.get("session_id") != handle.session_id:
                    continue
                await output.frame(frame)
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
    try:
        transport = make_transport(client, args.endpoint, args.model, args.api_key, effort=args.effort)
        spec = ApplicationSpec(model_transport=transport, workspace=args.workspace.resolve(),
                               permission_mode=args.permission_mode, max_context=args.max_context,
                               max_steps=args.max_steps, max_parallel_tool_calls=args.max_parallel_tool_calls)
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput(prompt=args.prompt, session_id=args.session, images=args.image_inputs))
            result = await _observe(app, handle, output, interrupted)
    except (ApplicationError, ExceptionGroup) as error:
        code = error.code if isinstance(error, ApplicationError) else "application_failed"
        if result is not None:
            return {**result, "cleanup_code": code}, 1
        return {"state": "failed", "code": code}, 2 if code in _INPUT_ERRORS else 1
    return result, {"succeeded": 0, "failed": 1, "cancelled": 130}[result["state"]]


_INPUT_ERRORS = {"invalid_turn_input", "invalid_value", "invalid_workspace", "session_not_found",
                 "invalid_auth_token", "invalid_max_steps", "invalid_max_parallel_tool_calls"}


async def _run(args, output) -> int:
    try:
        _validate(args)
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
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=30.0) as client:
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
            return asyncio.run(_run(args, Output(args.format, args.write_timeout)))
    except OutputError as error:
        _diagnose(str(error))
        return 1
    except KeyboardInterrupt:
        return 130
    except OSError:
        _diagnose("无法访问命令所需资源")
        return 1
