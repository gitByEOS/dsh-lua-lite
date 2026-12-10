"""本地命令的唯一注册表、输入分类与无副作用候选。"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class CommandResult:
    kind: str
    payload: Any = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class CommandCandidate:
    name: str
    description: str
    availability: str


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    description: str
    parameters: str = ""


@dataclass(frozen=True, slots=True)
class CommandInput:
    kind: str
    text: str
    name: str = ""
    argument: str | None = None
    message: str = ""


COMMANDS = (
    Command("/help", "查看命令与操作说明"),
    Command("/tasks", "查看后台任务与独立输出", "[job_id]"),
    Command("/agents", "查看当前树的Agent与来源", "[name-or-session_id]"),
    Command("/ask", "查看工具确认与问题回答", "[request_id]"),
    Command("/history", "预览项目历史，明确查看或继续", "[session_id | --next]"),
    Command("/resume", "选择根会话继续对话", "[session_id]"),
    Command("/model", "记下当前根的下一次模型，下一条消息才使用", "<model>"),
    Command("/new", "准备新根对话，不停止原会话"),
    Command("/stop", "停止当前所选轮次，不停止后台任务"),
    Command("/quit", "释放本应用资源并退出"),
)
_REGISTRY = {command.name: command for command in COMMANDS}


def classify(text: str) -> CommandInput:
    first = text.split("\n", 1)[0]
    intent = first.lstrip()
    if not intent.startswith("/"):
        return CommandInput("text", text)
    if intent.startswith("//"):
        index = len(first) - len(intent)
        return CommandInput("text", text[:index] + text[index + 1:])
    words = text.split()
    name = words[0] if words else "/"
    command = _REGISTRY.get(name)
    if command is None:
        return CommandInput("error", text, message="未知命令；请用 /help 查看，候选只用于补全")
    if "\n" in text or "\r" in text or len(words) > (2 if command.parameters else 1):
        return CommandInput("error", text, message=f"参数无效：{name} {command.parameters}".rstrip())
    argument = words[1] if len(words) == 2 else None
    if argument and argument.startswith("-") and not (name == "/history" and argument == "--next"):
        return CommandInput("error", text, message="不支持此参数；请用 /help 查看")
    return CommandInput("command", text, name, argument)


def candidates(text: str, availability) -> list[CommandCandidate]:
    intent = text.lstrip()
    if not intent.startswith("/") or intent.startswith("//") or any(char.isspace() for char in intent):
        return []
    query = intent[1:].casefold()
    return [CommandCandidate(command.name, command.description, availability(command.name))
            for command in COMMANDS if _matches(query, command.name[1:])]


def _matches(query, name):
    letters = iter(name.casefold())
    return all(any(letter == char for letter in letters) for char in query)
