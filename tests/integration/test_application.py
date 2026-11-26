import asyncio
from functools import wraps

from dsh_lua import ApplicationError, ApplicationSpec, RunInput, open_application


def bounded(test):
    @wraps(test)
    def run():
        return asyncio.run(asyncio.wait_for(test(), timeout=5))
    return run


def provider(service, body):
    return f"""
local catalog = require('profiles.backend')
local host = require('bridge.host')
catalog.plugins.custom = {{ setup = function(ctx)
    ctx:provide('{service}', function(request) {body} end)
end }}
return catalog
"""


async def expect_error(code, operation):
    try:
        await operation
    except ApplicationError as issue:
        assert issue.code == code
    else:
        raise AssertionError(f"应拒绝请求：{code}")


@bounded
async def test_ac_ap_001():
    spec = ApplicationSpec(catalog_source=provider("llm", "return request.messages[1].text .. '，你好'"),
                           caller_overlay=[{"op": "replace", "id": "llm", "plugin": "custom"}])
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput(prompt="嵌入调用"))
        assert (await handle.result())["text"] == "嵌入调用，你好"


@bounded
async def test_session_history_and_late_observation_are_isolated():
    messages = []

    async def model(request):
        messages.append(request["messages"])
        yield "你好"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        first = await app.start_turn(RunInput(prompt="开场"))
        assert (await first.result())["text"] == "你好"
        next_turn = await app.start_turn(RunInput(prompt="继续", session_id=first.session_id))
        assert (await next_turn.result())["state"] == "succeeded"
        assert messages[1] == [{"role": "user", "text": "开场"},
                               {"role": "assistant", "text": "你好"},
                               {"role": "user", "text": "继续"}]
        frames = [frame async for frame in first.frames()]
        assert {frame["turn_id"] for frame in frames} == {first.turn_id}
        facts = [frame["event_id"] for frame in frames if "event_id" in frame]
        assert facts == sorted(set(facts))
        assert [frame["kind"] for frame in frames if "event_id" in frame] == [
            "accepted", "input", "step_start", "permission", "model_input", "model_output", "step_end", "assistant", "terminal",
        ]


@bounded
async def test_distinct_instances_route_to_selected_lua_models():
    async def run(label):
        seen = []

        async def record(request):
            seen.append(request["messages"])
            return label

        source = provider("llm", f"return host.await('model_{label}', request)")
        spec = ApplicationSpec(catalog_source=source, host_operations={f"model_{label}": record},
                               caller_overlay=[{"op": "replace", "id": "llm", "plugin": "custom"}])
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput(prompt=f"你好，{label}"))
            assert (await handle.result())["text"] == label
        assert seen == [[{"role": "user", "text": f"你好，{label}"}]]

    await asyncio.gather(run("甲"), run("乙"))


@bounded
async def test_ac_ap_004():
    async def model(_):
        yield "无需消费者"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="测试"))
        assert (await handle.result())["text"] == "无需消费者"


@bounded
async def test_ac_ap_005():
    finish = asyncio.Event()

    async def model(_):
        yield "首段"
        await finish.wait()
        yield "末段"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="输出"))
        frames = handle.frames()
        try:
            async for frame in frames:
                if frame["kind"] == "preview":
                    assert frame["text"] == "首段"
                    break
            else:
                raise AssertionError("终态前未收到首帧")
            await frames.aclose()
        finally:
            finish.set()
        result = await handle.result()
        assert result["text"] == "首段末段"
        trace = result["trace"]
        assert trace["duration_ms"] >= trace["model_steps"][0]["duration_ms"]
        assert "first_text_ms" in trace["model_steps"][0]
        result["trace"]["model_steps"].clear()
        assert len((await handle.result())["trace"]["model_steps"]) == 1


@bounded
async def test_ac_ap_006():
    finish = asyncio.Event()
    calls = []

    async def model(request):
        calls.append(request)
        await finish.wait()
        yield "完成"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="首轮"))
        try:
            await expect_error("session_busy", app.start_turn(RunInput(prompt="次轮", session_id=handle.session_id)))
            await expect_error("session_not_found", app.start_turn(RunInput(prompt="串会话", session_id="不存在")))
        finally:
            finish.set()
        assert (await handle.result())["state"] == "succeeded"
    assert len(calls) == 1


@bounded
async def test_ac_ap_007():
    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def model(_):
        try:
            entered.set()
            await asyncio.Future()
            yield "不应输出"
        finally:
            cleaning.set()
            await release.wait()

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="请等待"))
        await entered.wait()
        close = asyncio.create_task(app.aclose())
        try:
            await cleaning.wait()
            await expect_error("application_closed", app.start_turn(RunInput(prompt="不得接纳")))
            assert not close.done()
        finally:
            release.set()
        await close
        assert (await handle.result())["state"] == "cancelled"


@bounded
async def test_ac_ap_009():
    calls = []

    async def model(_):
        calls.append(True)
        yield "执行"

    spec = ApplicationSpec(catalog_source=provider("permission_policy", "return 'requires_approval'"),
                           caller_overlay=[{"op": "replace", "id": "permission-policy", "plugin": "custom"}],
                           model_transport=model)
    async with open_application(spec) as app, open_application(spec) as other:
        for decision in ("deny", "allow", "cancel"):
            handle = await app.start_turn(RunInput(prompt="审批"))
            frames = handle.frames()
            async for frame in frames:
                if frame["kind"] == "approval_requested":
                    break
            else:
                raise AssertionError("未收到审批")
            if decision == "deny":
                await frames.aclose()
            request = frame["request_id"]
            assert (await app.get_approval(request))["turn_id"] == handle.turn_id
            assert await other.get_approval(request) is None
            assert not await other.respond_approval(request, "allow")
            if decision == "cancel":
                assert await app.cancel_turn(handle.session_id, handle.turn_id)
                assert not await app.cancel_turn(handle.session_id, handle.turn_id)
            else:
                assert await app.respond_approval(request, decision)
            assert not await app.respond_approval(request, "allow")
            assert await app.get_approval(request) is None
            result = await handle.result()
            assert result["state"] == {"deny": "failed", "allow": "succeeded", "cancel": "cancelled"}[decision]
            if decision == "deny":
                assert result["code"] == "permission_denied"
                assert calls == []
            else:
                remaining = [frame async for frame in frames]
                resolutions = [frame for frame in remaining if frame["kind"] == "approval_resolved"]
                assert len(resolutions) == 1
                assert resolutions[0]["decision"] == ("cancelled" if decision == "cancel" else "allow")
                assert resolutions[0]["request_id"] == request
                assert resolutions[0]["event_id"] < remaining[-1]["event_id"]
        assert calls == [True]


@bounded
async def test_cancelled_result_waiter_does_not_cancel_turn():
    entered, release = asyncio.Event(), asyncio.Event()

    async def model(_):
        entered.set()
        await release.wait()
        yield "正常结算"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        handle = await app.start_turn(RunInput(prompt="等待"))
        waiter = asyncio.create_task(handle.result())
        await entered.wait()
        waiter.cancel()
        try:
            await waiter
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("等待者应被取消")
        release.set()
        assert (await handle.result())["text"] == "正常结算"


@bounded
async def test_policy_denies_before_model_side_effect():
    calls = []

    async def model(request):
        calls.append(request)
        yield "不得执行"

    spec = ApplicationSpec(catalog_source=provider("permission_policy", "return 'deny'"),
                           caller_overlay=[{"op": "replace", "id": "permission-policy", "plugin": "custom"}],
                           model_transport=model)
    async with open_application(spec) as app:
        handle = await app.start_turn(RunInput(prompt="禁止"))
        assert (await handle.result())["code"] == "permission_denied"
        frames = [frame async for frame in handle.frames()]
        assert [frame["kind"] for frame in frames] == ["accepted", "input", "step_start", "permission", "step_end", "terminal"]
        assert frames[3]["decision"] == "deny"
        assert calls == []


@bounded
async def test_missing_provider_rejects_boot():
    spec = ApplicationSpec(caller_overlay=[{"op": "remove", "id": "permission-policy"}])
    try:
        async with open_application(spec):
            raise AssertionError("缺少权限提供方不应启动")
    except ApplicationError as issue:
        assert issue.code == "assembly_not_ready"
        assert "permission_policy" in str(issue.details)


@bounded
async def test_transport_failure_releases_session_without_replay():
    attempts = []

    async def model(request):
        attempts.append(request["messages"])
        if len(attempts) == 1:
            yield "仅预览"
            raise RuntimeError("私有错误")
        yield "成功"

    async with open_application(ApplicationSpec(model_transport=model)) as app:
        failed = await app.start_turn(RunInput(prompt="首次"))
        assert (await failed.result())["code"] == "host_operation_failed"
        recovered = await app.start_turn(RunInput(prompt="重试", session_id=failed.session_id))
        assert (await recovered.result())["text"] == "成功"
        assert attempts[-1] == [{"role": "user", "text": "首次"}, {"role": "user", "text": "重试"}]
