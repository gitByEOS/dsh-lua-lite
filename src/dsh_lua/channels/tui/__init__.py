"""独立终端入口，不调用CLI或引入第二套业务循环。"""

import argparse
import asyncio
import os
from pathlib import Path
import signal
import sys

from dsh_lua import ApplicationError, ApplicationSpec
from dsh_lua.host.configuration import disable_team_overlay, read_configuration
from dsh_lua.host.model_http import (
    bind_tls_trust, make_transport, model_client_timeout, responses_endpoint, tls_verify,
)
from dsh_lua.channels.tui.startup import ModelChoice, load_choices, parse_model, resolve_api_key


_INVALID_CONFIG = "装配文件必须是有效的 JSON 覆盖配置，且不超过 1 MiB"
_HISTORY_CONFIG = "只读历史不加载装配文件"
_HISTORY_TEAM = "只读历史不关闭团队模式"


def _parser():
    parser = argparse.ArgumentParser(prog="dsh-lua-tui", description="在终端继续本地对话并确认工具操作")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--workspace", type=Path, help="执行所在工作区")
    target.add_argument("--project", help="仅查看已有项目历史，无需模型配置")
    parser.add_argument("--config", type=Path, help="显式 JSON 插件装配覆盖文件")
    parser.add_argument("--disable-team-mode", action="store_true", help="关闭团队模式，已存开启的会话也关掉")
    parser.add_argument("--tls-trust", type=Path, default=None, help="额外 TLS CA 文件，覆盖 DSH_TLS_TRUST")
    parser.add_argument("--session", help="首先查看的会话标识")
    parser.add_argument("--models-file", type=Path, help="显式UTF-8模型候选文件")
    parser.add_argument("--model", help="初始模型意向，默认MODEL；仍需确认")
    parser.add_argument("--effort", help="推理档位，默认EFFORT；不能与候选文件并用")
    parser.add_argument("--permission-mode", choices=("read-only", "workspace-write", "danger-full-access"), default="read-only", help="文件权限，默认只读")
    parser.add_argument("--approval-policy", choices=("ask", "never"), default="ask", help="需要确认时询问或直接拒绝")
    parser.add_argument("--approval-tool", action="append", default=[], help="需要确认的已知工具，可重复指定")
    parser.add_argument("--statusline", help="底栏命令；未设置则不执行外部命令")
    return parser


def _home():
    value = os.environ.get("DSH_LUA_HOME", "~/.dsh-lua")
    if not value.strip() or "\x00" in value:
        raise ApplicationError("invalid_project_home")
    try:
        return Path(value).expanduser()
    except RuntimeError:
        raise ApplicationError("invalid_project_home") from None


def _catalog_refresh(args):
    path = getattr(args, "models_file", None)
    if not path or not os.environ.get("DSH_BASE_URL"):
        return None
    from dsh_lua.channels.tui.catalog import catalog_file, refresh_choices
    try:
        if Path(path).expanduser().resolve() != catalog_file().resolve():
            return None
    except OSError:
        return None
    return refresh_choices


async def _run(args):
    from dsh_lua.channels.tui.app import TuiApp
    from dsh_lua.channels.tui.controller import TuiController
    home = _home()
    if args.project:
        spec = ApplicationSpec(profile="history", project_home=home)
        return await _interface(TuiApp(TuiController(spec, project_id=args.project, session_id=args.session), statusline_command=args.statusline))
    import httpx
    from dsh_lua.channels.tui.selector import StartupApp
    if not args.workspace.is_dir():
        raise ApplicationError("invalid_workspace")
    bind_tls_trust(args.tls_trust)
    choices = load_choices(args)
    hint = args.model or os.environ.get("MODEL")
    if hint:
        hint, _ = parse_model(hint)
    on_refresh = _catalog_refresh(args)
    selected = await _interface(StartupApp(choices, model_hint=hint, on_refresh=on_refresh), is_selection=True)
    if selected is None:
        return 0
    endpoint = responses_endpoint(selected.base_url)
    api_key = resolve_api_key(selected)
    assembly = disable_team_overlay(args.assembly) if args.disable_team_mode else args.assembly
    user_overlay = assembly.get("user_overlay")
    caller_overlay = assembly.get("caller_overlay")
    if args.approval_tool:
        caller_overlay = [*(caller_overlay or ()), {
            "op": "replace", "id": "permission-policy", "plugin": "permission-policy",
            "config": {"tools": {name: "requires_approval" for name in args.approval_tool}},
        }]
    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=model_client_timeout(), verify=tls_verify(),
    ) as client:
        transport = make_transport(client, endpoint, selected.model, api_key, effort=selected.effort)
        transport.request_options = {"model": selected.model, "provider": selected.provider,
                                     "effort": selected.effort, "max_context": selected.max_context}
        spec = ApplicationSpec(workspace=args.workspace, project_home=home, model_transport=transport,
                               max_context=selected.max_context, permission_mode=args.permission_mode,
                               approval_policy=args.approval_policy, user_overlay=user_overlay,
                               caller_overlay=caller_overlay)
        return await _interface(TuiApp(TuiController(spec, session_id=args.session), statusline_command=args.statusline))


async def _interface(app, *, is_selection=False):
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    def close_from_signal():
        if is_selection:
            app.action_quit()
        else:
            app._begin_close()
    for number in signals:
        loop.add_signal_handler(number, close_from_signal)
    import termios
    terminal = sys.stdin.fileno() if sys.stdin.isatty() else None
    attributes = termios.tcgetattr(terminal) if terminal is not None else None
    try:
        result = await app.run_async()
        return result if is_selection else app.exit_status
    finally:
        if attributes is not None:
            termios.tcsetattr(terminal, termios.TCSANOW, attributes)
        for number in signals:
            loop.remove_signal_handler(number)


def main(argv=None):
    args = _parser().parse_args(argv)
    # 装配失败必须先于交互终端门槛，否则非法文件会被终端提示盖住。
    if args.project and args.config is not None:
        print(_HISTORY_CONFIG, file=sys.stderr)
        return 2
    if args.project and args.disable_team_mode:
        print(_HISTORY_TEAM, file=sys.stderr)
        return 2
    try:
        args.assembly = read_configuration(args.config)
    except ApplicationError as error:
        if error.code != "invalid_cli_config":
            raise
        print(_INVALID_CONFIG, file=sys.stderr)
        return 2
    if os.name != "posix" or not sys.stdin.isatty() or not sys.stdout.isatty():
        print("请在POSIX交互终端运行此命令", file=sys.stderr)
        return 2
    import termios
    terminal = sys.stdin.fileno()
    attributes = termios.tcgetattr(terminal)
    try:
        return _main(args)
    finally:
        termios.tcsetattr(terminal, termios.TCSANOW, attributes)


def _main(args):
    try:
        return asyncio.run(_run(args))
    except ModuleNotFoundError as error:
        if error.name not in {"prompt_toolkit", "rich", "httpx"}:
            raise
        print("请安装 dsh-lua[tui] 后运行终端界面", file=sys.stderr)
        return 2
    except ApplicationError as error:
        messages = {"invalid_models_file": "模型候选文件无效，请检查UTF-8、字段及1MiB限制",
                    "empty_model_choices": "模型候选为空，请在候选文件中添加模型",
                    "duplicate_models_field": "模型候选含重复字段，请保留唯一字段",
                    "duplicate_model_id": "模型候选ID重复，请为每个连接设置唯一ID",
                    "invalid_model_id": "模型候选ID只允许1至128个字母、数字、下划线或横线",
                    "models_file_effort_conflict": "候选文件不能与--effort同时使用，请在候选项中指定档位",
                    "invalid_endpoint": "请配置HTTPS或回环HTTP网关根地址，不能带认证信息或查询参数",
                    "invalid_tls_trust": "额外 TLS 证书必须是可读取的 CA 文件",
                    "invalid_model": "请通过--model、MODEL或候选文件指定模型",
                    "invalid_max_context": "窗口声明无效，请使用模型名[128k]或[1m]格式",
                    "invalid_effort": "推理档位无效，请使用none、minimal、low、medium、high或xhigh",
                    "invalid_model_credential_reference": "凭据引用无效，请填写环境变量名而非密钥",
                    "missing_model_credential": "所选模型的凭据环境变量不存在",
                    "invalid_auth_token": "凭据格式无效，请检查对应环境变量",
                    "invalid_workspace": "工作区不是可读取目录"}
        print(f"无法打开终端会话：{messages.get(error.code, error.code)}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except (OSError, ExceptionGroup):
        print("无法完成终端会话或确认资源释放", file=sys.stderr)
        return 1
