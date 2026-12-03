"""安装包内部验证问题生命周期，不代替TUI产品验收。"""

import asyncio
from contextlib import asynccontextmanager
from functools import wraps
from importlib.metadata import distribution
import json
from pathlib import Path

import pytest

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application


def bounded(test):
    @wraps(test)
    def run(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 25))
    return run


@pytest.fixture(autouse=True)
def installed_questions_package():
    import dsh_lua
    assert "site-packages" in Path(dsh_lua.__file__).parts
    direct = distribution("dsh-lua").read_text("direct_url.json")
    assert not json.loads(direct).get("dir_info", {}).get("editable")


def questions():
    return [
        {"id": "single", "prompt": "选择目标", "options": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}]},
        {"id": "multiple", "prompt": "选择功能", "multiple": True,
         "options": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}]},
        {"id": "text", "prompt": "补充中文说明"},
    ]


def answers():
    return {"single": "a", "multiple": ["b", "a"], "text": "  中文原文\n继续  "}


async def pending(app, handle):
    async with asyncio.timeout(5):
        while True:
            listed = await app.invoke("list_questions", {"session_id": handle.session_id})
            if listed["questions"]:
                return listed["questions"][0]
            if handle._task.done():
                raise AssertionError(await handle.result())
            await asyncio.sleep(0.001)


@asynccontextmanager
async def question_application(tmp_path, **options):
    outcomes, calls = [], []

    async def model(request):
        calls.append(request)
        tools = [item for item in request["messages"] if item.get("role") == "tool"]
        if tools:
            outcomes.extend(tools)
            yield "收到回答"
        else:
            yield {"kind": "tool_calls", "calls": [{"id": "ask-call", "name": "ask_user", "arguments": {"questions": questions()}}]}

    spec = ApplicationSpec(project_home=tmp_path, model_transport=model, **options)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput("请提问"))
        request = await pending(app, handle)
        yield app, handle, request, outcomes, calls


@bounded
async def test_question_answers_schema_and_public_facts(tmp_path):
    async with question_application(tmp_path) as (app, handle, request, outcomes, calls):
        assert request["state"] == "pending" and request["call_id"] == "ask-call"
        assert request["session_id"] == request["root_session_id"] == handle.session_id
        assert request["turn_id"] == handle.turn_id
        descriptor = next(tool for tool in calls[0]["tools"] if tool["name"] == "ask_user")
        assert descriptor["input_schema"]["additionalProperties"] is False
        with pytest.raises(ApplicationError, match="invalid_question_answers"):
            await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers() | {"single": "bad"}})
        assert await app.invoke("get_question", {"request_id": request["request_id"]}) == request
        assert await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
        assert (await handle.result())["state"] == "succeeded"
        assert outcomes[-1]["result"] == {"state": "succeeded", "value": {"request_id": request["request_id"], "answers": answers()}}
        assert await app.invoke("get_question", {"request_id": request["request_id"]}) is None
        assert not await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
        frames = [frame async for frame in handle.frames()]
        resolved = [frame for frame in frames if frame["kind"] == "question_resolved"]
        assert len(resolved) == 1 and resolved[0]["state"] == "answered" and resolved[0]["answers"] == answers()
        assert not any(frame["kind"].startswith("approval_") for frame in frames)


@bounded
@pytest.mark.parametrize("operation", ["cancel_turn", "interrupt_agent", "stop_tree", "close"])
async def test_question_cancellation_expires_without_reopening(tmp_path, operation):
    async with question_application(tmp_path) as (app, handle, request, outcomes, calls):
        if operation == "cancel_turn":
            assert await app.cancel_turn(handle.session_id, handle.turn_id)
        elif operation == "close":
            await app.aclose()
        else:
            assert await app.invoke(operation, {"session_id": handle.session_id})
        assert (await asyncio.wait_for(handle.result(), 5))["state"] == "cancelled"
        frames = [frame async for frame in handle.frames()]
        assert len([frame for frame in frames if frame["kind"] == "question_resolved" and frame["state"] == "expired"]) == 1
        assert len(calls) == 1 and not outcomes
        if operation != "close":
            assert await app.invoke("get_question", {"request_id": request["request_id"]}) is None
            assert not await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
            assert (await app.invoke("list_questions", {"session_id": handle.session_id}))["questions"] == []


@bounded
async def test_question_native_tool_task_cancellation_leaves_no_pending(tmp_path):
    async with question_application(tmp_path) as (app, handle, request, outcomes, calls):
        driver = app._turns[handle.turn_id]
        job = next(iter(driver.jobs))
        job.cancel()
        done, _ = await asyncio.wait({job}, timeout=3)
        if not done:
            await app.cancel_turn(handle.session_id, handle.turn_id)
            await handle.result()
            pytest.fail("单独取消原生工具仍阻塞，问题未失效")
        assert await app.invoke("get_question", {"request_id": request["request_id"]}) is None
        assert not await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
        result = await asyncio.wait_for(handle.result(), 5)
        assert result["state"] == "cancelled" and len(calls) == 1


@bounded
async def test_question_application_and_owner_isolation(tmp_path):
    async with question_application(tmp_path / "first") as (first, handle, request, outcomes, calls):
        async with question_application(tmp_path / "second") as (second, other, foreign, _, _):
            assert await second.invoke("get_question", {"request_id": request["request_id"]}) is None
            assert not await second.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
            assert await first.invoke("get_question", {"request_id": foreign["request_id"]}) is None
            assert await first.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
            assert await second.invoke("respond_question", {"request_id": foreign["request_id"], "answers": answers()})
            await handle.result()
            await other.result()


@bounded
async def test_question_observer_cancellation_does_not_cancel_request(tmp_path):
    async with question_application(tmp_path) as (app, handle, request, outcomes, calls):
        observer = handle.frames()
        await anext(observer)
        await observer.aclose()
        waiter = asyncio.create_task(handle.result())
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert await app.invoke("get_question", {"request_id": request["request_id"]}) == request
        assert await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
        assert (await handle.result())["state"] == "succeeded"


@bounded
async def test_question_old_answer_cannot_wake_new_turn_or_cold_application(tmp_path):
    async with question_application(tmp_path) as (app, first, request, outcomes, calls):
        assert await app.cancel_turn(first.session_id, first.turn_id)
        assert (await first.result())["state"] == "cancelled"
        second = await app.start_turn(RunInput("继续但重新提问", session_id=first.session_id))
        current = await pending(app, second)
        assert current["request_id"] != request["request_id"] and current["turn_id"] != request["turn_id"]
        assert not await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
        assert await app.invoke("get_question", {"request_id": current["request_id"]}) == current
        assert len(calls) == 2
        assert await app.invoke("respond_question", {"request_id": current["request_id"], "answers": answers()})
        assert (await second.result())["state"] == "succeeded"
    async with open_application(ApplicationSpec(project_home=tmp_path)) as restored:
        assert await restored.invoke("get_question", {"request_id": current["request_id"]}) is None
        assert not await restored.invoke("respond_question", {"request_id": current["request_id"], "answers": answers()})


@bounded
async def test_question_same_application_roots_do_not_list_foreign_pending(tmp_path):
    async with question_application(tmp_path) as (app, first, request, outcomes, calls):
        second = await app.start_turn(RunInput("另一个根会话"))
        foreign = await pending(app, second)
        assert (await app.invoke("list_questions", {"session_id": first.session_id}))["questions"] == [request]
        assert (await app.invoke("list_questions", {"session_id": second.session_id}))["questions"] == [foreign]
        await app.cancel_turn(first.session_id, first.turn_id)
        assert await app.invoke("get_question", {"request_id": foreign["request_id"]}) == foreign
        await app.invoke("respond_question", {"request_id": foreign["request_id"], "answers": answers()})
        assert (await first.result())["state"] == "cancelled"
        assert (await second.result())["state"] == "succeeded"


@bounded
async def test_question_parallel_calls_answer_out_of_order(tmp_path):
    async def model(request):
        if any(item.get("role") == "tool" for item in request["messages"]):
            yield "两个问题已完成"
        else:
            yield {"kind": "tool_calls", "calls": [
                {"id": call_id, "name": "ask_user", "arguments": {"questions": questions()}}
                for call_id in ("first", "second")]}

    async with open_application(ApplicationSpec(project_home=tmp_path, model_transport=model)) as app:
        handle = await app.start_turn(RunInput("并行提问"))
        async with asyncio.timeout(5):
            while len((requests := (await app.invoke("list_questions", {"session_id": handle.session_id}))["questions"])) != 2:
                await asyncio.sleep(0.001)
        assert await app.invoke("respond_question", {"request_id": requests[1]["request_id"], "answers": answers()})
        assert (await app.invoke("list_questions", {"session_id": handle.session_id}))["questions"] == [requests[0]]
        assert await app.invoke("respond_question", {"request_id": requests[0]["request_id"], "answers": answers()})
        assert (await asyncio.wait_for(handle.result(), 5))["state"] == "succeeded"


@bounded
async def test_question_child_is_rejected_without_pending(tmp_path):
    outcomes = []

    async def model(request):
        if request["messages"][0].get("source", {}).get("kind") != "agent-message":
            if any(item.get("role") == "tool" for item in request["messages"]):
                yield "根轮已完成"
            else:
                yield {"kind": "tool_calls", "calls": [{"id": "child", "name": "subagent", "arguments": {
                    "name": "worker", "description": "核对提问边界", "prompt": "子任务"}}]}
        elif any(item.get("role") == "tool" for item in request["messages"]):
            outcomes.extend(item for item in request["messages"] if item.get("role") == "tool")
            yield "子代理不能提问"
        else:
            yield {"kind": "tool_calls", "calls": [{"id": "child-ask", "name": "ask_user", "arguments": {"questions": questions()}}]}

    async with open_application(ApplicationSpec(project_home=tmp_path, model_transport=model)) as app:
        handle = await app.start_turn(RunInput("启动子任务"))
        await asyncio.wait_for(app.invoke("wait", {"session_id": handle.session_id}), 8)
        assert outcomes[-1]["result"] == {"state": "failed", "code": "question_root_required"}
        agents = (await app.invoke("list_agents", {"session_id": handle.session_id}))["agents"]
        assert len(agents) == 2
        for agent in agents:
            assert (await app.invoke("list_questions", {"session_id": agent["session_id"]}))["questions"] == []


@bounded
async def test_question_requires_approval_is_denied_without_approval(tmp_path, monkeypatch):
    from dsh_lua.application import Application
    authorizations, outcomes = [], []

    async def forbidden(*args):
        authorizations.append(args)
        raise AssertionError("问答不能调用授权答复")

    monkeypatch.setattr(Application, "respond_approval", forbidden)

    async def model(request):
        tools = [item for item in request["messages"] if item.get("role") == "tool"]
        if tools:
            outcomes.extend(tools)
            yield "问题许可被拒绝"
        else:
            yield {"kind": "tool_calls", "calls": [{"id": "ask", "name": "ask_user", "arguments": {"questions": questions()}}]}

    overlay = [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                "config": {"tools": {"ask_user": "requires_approval"}}}]
    async with open_application(ApplicationSpec(project_home=tmp_path, model_transport=model, caller_overlay=overlay)) as app:
        handle = await app.start_turn(RunInput("审批不应出现"))
        assert (await asyncio.wait_for(handle.result(), 5))["state"] == "succeeded"
        assert outcomes[-1]["result"] == {"state": "failed", "code": "permission_denied"}
        frames = [frame async for frame in handle.frames()]
        assert not any(frame["kind"].startswith("approval_") or frame["kind"].startswith("question_") for frame in frames)
        assert not authorizations


@bounded
async def test_question_resolution_flush_failure_does_not_resume_model(tmp_path, monkeypatch):
    from dsh_lua.host.project_store import ProjectStore
    calls = []
    async def model(request):
        calls.append(request)
        if len(calls) == 1:
            yield {"kind": "tool_calls", "calls": [{"id": "ask", "name": "ask_user", "arguments": {"questions": questions()}}]}
        else:
            yield "不应在答复耐久失败后请求"
    app = None
    with pytest.raises((ApplicationError, ExceptionGroup)):
        async with open_application(ApplicationSpec(project_home=tmp_path, model_transport=model)) as app:
            turn = await app.start_turn(RunInput("耐久拒绝"))
            request = await pending(app, turn)
            def failed_flush(self):
                raise ApplicationError("storage_error")
            monkeypatch.setattr(ProjectStore, "_flush", failed_flush)
            with pytest.raises(ApplicationError, match="storage_error"):
                await app.invoke("respond_question", {"request_id": request["request_id"], "answers": answers()})
            await asyncio.sleep(0.05)
            assert len(calls) == 1
    assert app is not None and len(calls) == 1
