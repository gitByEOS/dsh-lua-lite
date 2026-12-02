"""声明式装配从安装版命令进入同一 Lua Loader。"""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

import pytest


_SPEC = spec_from_file_location("cli_configuration_support", Path(__file__).with_name("test_cli_persistence.py"))
support = module_from_spec(_SPEC)
_SPEC.loader.exec_module(support)
bounded, command, endpoint, send, complete = (support.bounded, support.command, support.endpoint,
                                              support.send, support.complete)


def policy(decision):
    return {"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
            "config": {"tools": {"read_file": decision}}}


@pytest.mark.parametrize("payload", [
    '{', '[]', '{"catalog_source":"return {}"}', '{"user_overlay":[],"user_overlay":[]}',
    json.dumps({"caller_overlay": [{"op": "replace", "id": "permission-policy", "plugin": "missing"}]}),
    json.dumps({"caller_overlay": [policy("ask")]}),
    json.dumps({"caller_overlay": [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                                    "config": {"tools": {"unknown": "allow"}}}]}),
    json.dumps({"caller_overlay": [{"op": "remove", "id": "missing"}]}),
    json.dumps({"caller_overlay": [{"op": "remove", "id": "llm"}]}),
    json.dumps({"caller_overlay": [{"op": "remove", "id": "application"}]}),
    None,
])
@bounded
async def test_ac_cl_035(tmp_path, payload):
    configuration = tmp_path / "assembly.json"
    if payload is None:
        import os
        os.mkfifo(configuration)
    else:
        configuration.write_text(payload, encoding="utf-8")

    async def reply(writer):
        raise AssertionError("非法装配不得发模型请求")

    async with endpoint(reply) as (url, requests):
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "配置校验模型"}
        async with command(tmp_path / "home", "run", "--workspace", str(tmp_path), "--config", str(configuration),
                           "--format", "jsonl", "--", "禁止执行配置源码", env=gateway) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 2, (stdout.decode(), stderr.decode())
        frames = support.frames_from(stdout)
        assert len(frames) == 1 and frames[0]["kind"] == "result" and frames[0]["state"] == "failed"
        assert frames[0]["code"] in {"invalid_cli_config", "invalid_assembly", "assembly_not_ready", "application_service_missing"}
        assert "session_id" not in frames[0] and stderr and requests == []


async def configured_tool_results(tmp_path, user_decision, caller_decision):
    (tmp_path / "read.txt").write_text("覆盖层正文036", encoding="utf-8")
    configuration = tmp_path / "assembly.json"
    caller = policy(caller_decision)
    caller["config"]["tools"]["create_file"] = "allow"
    configuration.write_text(json.dumps({"user_overlay": [policy(user_decision)],
                                         "caller_overlay": [caller]}), encoding="utf-8")
    requests, outcomes = [], {}

    async def reply(writer):
        outputs = [item for item in requests[-1]["input"] if item.get("type") == "function_call_output"]
        if not outputs:
            calls = [support.tool_call("read_file", "read036", {"name": "read.txt"}),
                     support.tool_call("create_file", "write036", {"name": "forbidden.txt", "text": "越权"})]
            await send(writer, complete(output=calls))
            return
        outcomes.update({item["call_id"]: json.loads(item["output"]) for item in outputs})
        await send(writer, complete("覆盖已生效036"))

    async with endpoint(reply) as (url, captured):
        requests = captured
        gateway = {"DSH_BASE_URL": url.removesuffix("/v1/responses"), "MODEL": "覆盖模型036"}
        async with command(tmp_path / "home", "run", "--workspace", str(tmp_path), "--config", str(configuration),
                           "--permission-mode", "read-only", "--format", "jsonl", "--", "核对覆盖", env=gateway) as process:
            stdout, stderr = await process.communicate()
            assert process.returncode == 0, (stdout.decode(), stderr.decode())
        assert support.frames_from(stdout)[-1]["state"] == "succeeded"
    assert len(requests) == 2
    return outcomes


@pytest.mark.parametrize("user_decision,caller_decision", [("deny", "allow"), ("allow", "deny")])
@bounded
async def test_ac_cl_036(tmp_path, user_decision, caller_decision):
    outcomes = await configured_tool_results(tmp_path, user_decision, caller_decision)
    if caller_decision == "allow":
        assert outcomes["read036"]["state"] == "succeeded"
        assert outcomes["read036"]["value"]["text"] == "覆盖层正文036"
    else:
        assert outcomes["read036"] == {"state": "failed", "code": "permission_denied"}


@pytest.mark.parametrize("user_decision,caller_decision", [("deny", "allow"), ("allow", "deny")])
@bounded
async def test_ac_cl_037(tmp_path, user_decision, caller_decision):
    outcomes = await configured_tool_results(tmp_path, user_decision, caller_decision)
    assert outcomes["write036"] == {"state": "failed", "code": "permission_denied"}
    assert not (tmp_path / "forbidden.txt").exists()
