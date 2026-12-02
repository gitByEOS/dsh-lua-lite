"""配置只携带装配数据，渠道不能借配置执行外部源码。"""

import asyncio
import json
import os
import tempfile

import pytest

from dsh_lua import ApplicationError
from dsh_lua.channels.cli.output import Output


def test_later_turn_acceptance_remains_a_top_level_frame():
    frame = {"kind": "turn_accepted", "session_id": "child", "turn_id": "later",
             "root_session_id": "root", "event_id": 7}
    with tempfile.TemporaryFile() as target:
        asyncio.run(Output("jsonl", 1, target.fileno()).frame(frame))
        target.seek(0)
        assert json.loads(target.read()) == {"version": 1, **frame}


def read_configuration(path):
    from dsh_lua.channels.cli.configuration import read_configuration as read
    return read(path)


def test_configuration_is_explicit_and_preserves_overlay_order(tmp_path):
    assert read_configuration(None) == {}
    path = tmp_path / "assembly.json"
    value = {"user_overlay": [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                               "config": {"tools": {"read_file": "requires_approval"}}}],
             "caller_overlay": []}
    path.write_text(json.dumps(value), encoding="utf-8")
    assert read_configuration(path) == value


@pytest.mark.parametrize("payload", [
    "[]", "null", "true", '{"profile":"history"}', '{"catalog_source":"return {}"}',
    '{"workspace":"/"}', '{"permission_mode":"danger-full-access"}',
    '{"user_overlay":null}', '{"user_overlay":{}}', '{"user_overlay":[false]}',
    '{"user_overlay":[],"user_overlay":[]}', '{"user_overlay":[{"config":NaN}]}',
    '{"caller_overlay":[{"config":Infinity}]}', '{"caller_overlay":[{"config":1e999}]}',
    '{"caller_overlay":[{"config":"\\ud800"}]}', '{',
])
def test_configuration_rejects_invalid_data(tmp_path, payload):
    path = tmp_path / "assembly.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ApplicationError, match="invalid_cli_config"):
        read_configuration(path)


def test_configuration_rejects_non_files_and_oversized_input(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    large = tmp_path / "large.json"
    large.write_bytes(b" " * (1024 * 1024 + 1))
    for path in (tmp_path, tmp_path / "missing", fifo, large):
        with pytest.raises(ApplicationError, match="invalid_cli_config"):
            read_configuration(path)


def test_cli_passes_only_explicit_assembly_to_application(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from dsh_lua.channels import cli

    configuration = tmp_path / "assembly.json"
    value = {"caller_overlay": [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                                 "config": {"tools": {"read_file": "requires_approval"}}}]}
    configuration.write_text(json.dumps(value), encoding="utf-8")
    args = cli._parser().parse_args(["run", "--workspace", str(tmp_path), "--config", str(configuration), "输入"])
    args.model, args.max_parallel_tool_calls = "单测模型", 10
    args.endpoint, args.api_key, args.max_context = "http://127.0.0.1/v1/responses", None, None
    args.assembly, args.image_inputs = read_configuration(args.config), ()
    captured = []

    class Application:
        async def start_turn(self, request):
            assert request.prompt == "输入"
            return SimpleNamespace(session_id="root", turn_id="turn")

    @asynccontextmanager
    async def application(spec):
        captured.append(spec)
        yield Application()

    async def observe(*args):
        return {"state": "succeeded"}

    monkeypatch.setattr(cli, "open_application", application)
    monkeypatch.setattr(cli, "_observe", observe)
    result, status = asyncio.run(cli._turn(args, None, None, None))
    assert status == 0 and result["state"] == "succeeded"
    assert captured[0].caller_overlay == value["caller_overlay"]
    assert captured[0].user_overlay is None and captured[0].profile == "backend"
    assert captured[0].permission_mode is None and captured[0].workspace == tmp_path.resolve()


def test_observation_denies_pending_request_and_keeps_later_acceptance():
    from types import SimpleNamespace
    from dsh_lua.channels.cli import _observe

    replies, frames = [], []
    page = {"cursor": 3, "is_settled": True, "events": [
        {"kind": "accepted", "session_id": "root", "turn_id": "initial"},
        {"kind": "accepted", "session_id": "child", "turn_id": "child-turn"},
        {"kind": "approval_requested", "request_id": "approval", "session_id": "root", "turn_id": "initial"},
    ]}

    class Application:
        async def invoke(self, operation, payload):
            if operation == "observe":
                return page
            assert operation == "wait"
            return {"state": "succeeded"}

        async def respond_approval(self, request_id, decision):
            replies.append((request_id, decision))

    class Output:
        format = "jsonl"

        async def frame(self, frame):
            frames.append(frame)

    async def run():
        return await _observe(Application(), SimpleNamespace(session_id="root", turn_id="initial"),
                              Output(), asyncio.Event())

    assert asyncio.run(run())["state"] == "succeeded"
    assert replies == [("approval", "deny")]
    assert [frame["kind"] for frame in frames] == ["accepted", "turn_accepted", "approval_requested"]
    assert frames[1]["session_id"] == "child"


@pytest.mark.parametrize("config", [False, None, [], {"tools": []}, {"tools": {"unknown": "allow"}},
                                    {"tools": {"read_file": "ask"}}, {"unknown": True}])
def test_lua_loader_rejects_invalid_policy_before_execution(tmp_path, config):
    from dsh_lua import ApplicationSpec, open_application

    async def run():
        spec = ApplicationSpec(project_home=tmp_path / "home", caller_overlay=[{
            "op": "replace", "id": "permission-policy", "plugin": "permission-policy", "config": config,
        }])
        with pytest.raises(ApplicationError, match="invalid_assembly"):
            async with open_application(spec):
                pytest.fail("非法策略不能就绪")

    asyncio.run(run())


@pytest.mark.parametrize("code", ["invalid_assembly", "assembly_not_ready", "application_service_missing", "turn_backend_missing"])
def test_invalid_assembly_is_a_startup_refusal(tmp_path, monkeypatch, code):
    from contextlib import asynccontextmanager
    from dsh_lua.channels import cli

    args = cli._parser().parse_args(["run", "--workspace", str(tmp_path), "输入"])
    args.model, args.max_parallel_tool_calls = "单测模型", 10
    args.endpoint, args.api_key, args.max_context = "http://127.0.0.1/v1/responses", None, None
    args.assembly = {}

    @asynccontextmanager
    async def application(spec):
        raise ApplicationError(code)
        yield

    monkeypatch.setattr(cli, "open_application", application)
    result, status = asyncio.run(cli._turn(args, None, None, None))
    assert status == 2 and result == {"state": "failed", "code": code}


@pytest.mark.parametrize("user_decision,caller_decision", [("deny", "requires_approval"), ("requires_approval", "allow")])
def test_lua_policy_uses_loader_layer_order_without_executors(tmp_path, user_decision, caller_decision):
    from dsh_lua import ApplicationSpec, open_application

    source = """
local catalog = require('profiles.backend')
catalog.plugins['policy-inspector'] = { inject = { permission_policy = true }, setup = function(ctx)
    ctx:provide('application', function(_, input) return ctx.permission_policy(input) end)
end }
catalog.profiles.inspect = { bundles = {}, overlay = {
    { op = 'add', id = 'permission-policy', plugin = 'permission-policy' },
    { op = 'add', id = 'application', plugin = 'policy-inspector' },
} }
return catalog
"""

    def overlay(decision):
        return [{"op": "replace", "id": "permission-policy", "plugin": "permission-policy",
                 "config": {"tools": {"read_file": decision}}}]

    async def run():
        spec = ApplicationSpec(catalog_source=source, profile="inspect", project_home=tmp_path / "home",
                               user_overlay=overlay(user_decision), caller_overlay=overlay(caller_decision))
        async with open_application(spec) as app:
            assert await app.invoke("policy", {"operation": "read_file", "access": "read"}) == caller_decision
            assert await app.invoke("policy", {"operation": "read_file", "access": "write"}) == "deny"
            assert await app.invoke("policy", {"operation": "model"}) == "allow"
    asyncio.run(run())
