"""侧栏快照与公共展示事件，不持有应用或网络连接。"""

from typing import Literal, NotRequired, TypedDict

KINDS = ("user", "draft", "thinking", "tool", "approval", "question", "settled")


class SidebarEvent(TypedDict):
    id: str
    kind: Literal["user", "draft", "thinking", "tool", "approval", "question", "settled"]
    turn_id: str
    session_id: NotRequired[str]
    revision: NotRequired[int]
    text: NotRequired[str]
    call_id: NotRequired[str]
    phase: NotRequired[str]
    name: NotRequired[str]
    display: NotRequired[str]
    added: NotRequired[int]
    removed: NotRequired[int]
    request_id: NotRequired[str]
    operation: NotRequired[str]
    questions: NotRequired[list[dict]]
    answers: NotRequired[dict]
    decision: NotRequired[str]
    state: NotRequired[str]
    code: NotRequired[str | None]


class SidebarSnapshot(TypedDict):
    session_id: str | None
    running: bool
    events: list[SidebarEvent]
    error: NotRequired[str | None]
    workspace: NotRequired[str]
    permission: NotRequired[str]
    branch: NotRequired[str]
    changes: NotRequired[dict]
    model: NotRequired[str]
    effort: NotRequired[str]
    max_context: NotRequired[int | None]
    usage: NotRequired[dict | None]
