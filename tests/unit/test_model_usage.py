"""模型计量从标准成功终态进入Lua公开事实，不按字节估算。"""

import asyncio
import hashlib
import json

import httpx
import pytest

from dsh_lua import ApplicationSpec, RunInput, open_application
from dsh_lua.host.model_http import make_transport


def response(usage):
    packet = {"type": "response.completed", "response": {"status": "completed", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "真实正文"}]}], "usage": usage}}
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          content="data: " + json.dumps(packet) + "\n\n")


def test_ac_cl_040(tmp_path):
    seen = []

    def handle(request):
        seen.append(json.loads(request.content))
        return response({
            "input_tokens": 64, "output_tokens": 12, "total_tokens": 76,
            "input_tokens_details": {"cached_tokens": 20},
        })

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "计量模型", None)
            async with open_application(ApplicationSpec(project_home=tmp_path / "home", model_transport=transport)) as app:
                handle_turn = await app.start_turn(RunInput("计量问题"))
                frames = [frame async for frame in handle_turn.frames()]
                assert (await handle_turn.result())["state"] == "succeeded"
                output = next(frame for frame in frames if frame["kind"] == "model_output")
                body = seen[0]
                prefix = hashlib.sha256(json.dumps(
                    body["input"], ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                ).encode()).hexdigest()
                identity = output["cache_identity"]
                assert identity["prefix_hash"] == prefix
                assert identity["cache_key_hash"] == hashlib.sha256(body["prompt_cache_key"].encode()).hexdigest()
                assert identity["routing_state"] is False
                assert output["usage"]["cache_read_input_tokens"] == 20
                dumped = json.dumps(identity, ensure_ascii=False)
                assert "计量问题" not in dumped and body["prompt_cache_key"] not in dumped
    asyncio.run(run())


def test_responses_usage_is_persisted_as_public_model_output(tmp_path):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response({
            "input_tokens": 64, "output_tokens": 12, "total_tokens": 76,
            "input_tokens_details": {"cached_tokens": 20}, "private_token": "不能公开",
        }))) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "计量模型", None)
            async with open_application(ApplicationSpec(project_home=tmp_path / "home", model_transport=transport)) as app:
                handle = await app.start_turn(RunInput("计量问题"))
                frames = [frame async for frame in handle.frames()]
                assert (await handle.result())["state"] == "succeeded"
                output = next(frame for frame in frames if frame["kind"] == "model_output")
                assert output["usage"] == {"input_tokens": 64, "output_tokens": 12, "total_tokens": 76,
                    "cache_read_input_tokens": 20, "input_includes_cache": True}
                project = (await app.invoke("project_info", {}))["project_id"]
                history = await app.invoke("read_session", {"project_id": project, "session_id": handle.session_id})
                saved = next(event for event in history["events"] if event["kind"] == "model_output")
                assert saved["usage"] == output["usage"] and "private_token" not in json.dumps(frames)
    asyncio.run(run())


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": True, "output_tokens": 1, "total_tokens": 2},
    {"input_tokens": -1, "output_tokens": 1, "total_tokens": 1},
    {"input_tokens": 10, "output_tokens": 1, "total_tokens": 2},
    {"input_tokens": 2**63, "output_tokens": 1, "total_tokens": 2**63 + 1},
    {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11, "input_tokens_details": {"cached_tokens": True}},
    {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11, "input_tokens_details": {"cached_tokens": 12}}])
def test_invalid_or_missing_usage_is_absent_not_zero(tmp_path, usage):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response(usage))) as client:
            transport = make_transport(client, "https://example.invalid/v1/responses", "模型", None)
            async with open_application(ApplicationSpec(project_home=tmp_path / "home", model_transport=transport)) as app:
                turn = await app.start_turn(RunInput("问题"))
                frames = [frame async for frame in turn.frames()]
                assert (await turn.result())["state"] == "succeeded"
                assert "usage" not in next(frame for frame in frames if frame["kind"] == "model_output")
    asyncio.run(run())
