"""Pop适配的真实Lua后端内部回归，不作为UI产品验收。"""

import asyncio

from dsh_lua import ApplicationSpec
from dsh_lua.channels.tui.controller import TuiController


def run(awaitable):
    return asyncio.run(asyncio.wait_for(awaitable, 20))


async def reached(predicate):
    async with asyncio.timeout(10):
        while not predicate():
            await asyncio.sleep(0.01)


def test_real_jobs_have_independent_observer_and_confirmed_owner_kill(tmp_path):
    async def case():
        async def model(request):
            if any(message.get("role") == "tool" for message in request["messages"]):
                yield "任务已登记"
            else:
                yield {"kind": "tool_calls", "calls": [{"id": "background", "name": "bash", "arguments": {"command": "printf '独立观察'; sleep 10", "background": True}}]}
        value = TuiController(ApplicationSpec(project_home=tmp_path / "home", workspace=tmp_path, model_transport=model, permission_mode="danger-full-access"))
        await value.open()
        try:
            assert await value.submit("后台任务")
            await reached(lambda: bool(value.state.jobs))
            listing = (await value.execute_command("/tasks")).payload
            detail = (await value.perform_popup("select", listing.target, listing.items[0].id)).payload
            async with asyncio.timeout(5):
                while "独立观察" not in str(detail.details):
                    await asyncio.sleep(0.02)
                    detail = (await value.perform_popup("refresh", detail.target)).payload
            output = await value.app.invoke("job_output", {"session_id": value.state.session_id, "job_id": listing.items[0].id})
            assert "独立观察" in output["stdout"]["text"]
            confirm = (await value.perform_popup("stop", detail.target)).payload
            assert (await value.perform_popup("confirm", confirm.target)).kind == "stopped"
        finally:
            await value.close()
    run(case())


def test_real_question_answer_routes_do_not_grant_tool_approval(tmp_path):
    async def case():
        async def model(request):
            if any(message.get("role") == "tool" for message in request["messages"]):
                yield "问答完成"
            else:
                yield {"kind": "tool_calls", "calls": [{"id": "ask", "name": "ask_user", "arguments": {"questions": [{"id": "choice", "prompt": "请选择", "options": [{"id": "yes", "label": "是"}, {"id": "no", "label": "否"}]}]}}]}
        value = TuiController(ApplicationSpec(project_home=tmp_path / "home", workspace=tmp_path, model_transport=model))
        await value.open()
        try:
            assert await value.submit("询问用户")
            await reached(lambda: any(event["kind"] == "question_requested" for event in value.state.events))
            popup = (await value.execute_command("/ask")).payload
            assert len(popup.items) == 1
            detail = (await value.perform_popup("select", popup.target, popup.items[0].id)).payload
            assert detail.kind == "question"
            assert (await value.perform_popup("answer", detail.target, {"choice": "invalid"})).kind == "error"
            assert (await value.perform_popup("answer", detail.target, {"choice": "yes"})).kind == "popup"
            await reached(lambda: value.state.turn_state == "succeeded")
            assert not any(event["kind"].startswith("approval_") for event in value.state.events)
        finally:
            await value.close()
    run(case())


def test_real_approval_center_combines_pending_requests_from_two_roots(tmp_path):
    async def case():
        (tmp_path / "read.txt").write_text("审批正文", encoding="utf-8")
        async def model(request):
            if any(message.get("role") == "tool" for message in request["messages"]):
                yield "审批结算"
            else:
                yield {"kind": "tool_calls", "calls": [{"id": "read", "name": "read_file", "arguments": {"name": "read.txt"}}]}
        overlay = [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy", "config": {"tools": {"read_file": "requires_approval"}}}]
        value = TuiController(ApplicationSpec(project_home=tmp_path / "home", workspace=tmp_path, model_transport=model, caller_overlay=overlay))
        await value.open()
        try:
            assert await value.submit("第一根请求")
            await reached(lambda: bool(value.state.approvals))
            first_request = next(iter(value.state.approvals))
            value.new_session()
            assert await value.submit("第二根请求")
            await reached(lambda: bool(value.state.approvals))
            second_request = next(iter(value.state.approvals))
            popup = (await value.execute_command("/ask")).payload
            assert {item.id for item in popup.items} == {first_request, second_request}
            assert len(value.state.approvals) == 1
            detail = (await value.execute_command("/ask " + first_request)).payload
            assert detail.details["lines"][:2] == ("工具：read_file", '参数：{"name": "read.txt"}')
            assert (await value.perform_popup("deny", detail.target)).kind == "popup"
            assert (await value.approval(second_request))["state"] == "pending"
        finally:
            await value.close()
    run(case())


def test_real_history_preview_view_continue_boundaries(tmp_path):
    async def case():
        requests = []
        async def model(request):
            requests.append(request)
            yield "保留正文"
        value = TuiController(ApplicationSpec(project_home=tmp_path / "home", model_transport=model))
        await value.open()
        try:
            assert await value.submit("原始输入")
            await reached(lambda: value.state.turn_state == "succeeded")
            root = value.state.session_id
            value.new_session()
            detail = (await value.execute_command("/history " + root)).payload
            assert "保留正文" in str(detail.details) and value.state.session_id is None
            await value.perform_popup("view", detail.target)
            assert value.is_read_only and not await value.submit("不应提交")
            assert len(requests) == 1
            await value.perform_popup("continue", detail.target)
            assert not value.is_read_only and await value.submit("继续")
            await reached(lambda: value.state.turn_state == "succeeded")
            assert len(requests) == 2 and "保留正文" in str(requests[-1]["messages"])
        finally:
            await value.close()
    run(case())
