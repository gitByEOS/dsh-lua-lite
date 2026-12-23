"""用独立 Lua worker 和受控屏障验证工具行为。"""

import asyncio
from contextlib import nullcontext
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

from dsh_lua import ApplicationError, ApplicationSpec, ImageInput, RunInput, open_application
from dsh_lua.host.tool_process import ToolProcesses


ROOT = Path(__file__).resolve().parents[2]
CATALOG = """
local catalog = require('profiles.backend')
local Values = require('cordis.values')
catalog.plugins.probe = { inject = { tools = true }, setup = function(ctx)
    local tools = ctx.tools
    assert(#tools:list(ctx) == 0, '移除工作区工具后注册表应为空')
    local definition = {
        name = 'zebra', description = '探针',
        input_schema = { type = 'object', required = Values.array() },
        executor = { module = 'tools.probe', export = 'run' },
    }
    tools:register(ctx, definition)
    definition.name = 'apple'
    tools:register(ctx, definition)
    definition.input_schema.type = 'string'
    definition.executor.export = 'changed'
    local ok, issue = pcall(tools.register, tools, ctx, definition)
    assert(not ok and issue.code == 'invalid_tool_definition')
    definition.input_schema.type = 'object'
    ok, issue = pcall(tools.register, tools, ctx, definition)
    assert(not ok and issue.code == 'tool_already_registered')
    ctx:provide('application', function(operation)
        if operation == 'mutate' then
            local found = tools:get(ctx, 'zebra')
            found.input_schema.type = 'boolean'
            local listed = tools:list(ctx)
            listed[1].executor.export = 'other'
        end
        return tools:list(ctx)
    end)
end }
return catalog
"""


def test_ac_tl_005():
    async def run():
        spec = ApplicationSpec(catalog_source=CATALOG, caller_overlay=[
            {"op": "remove", "id": "workspace-tools"},
            {"op": "remove", "id": "tool-subagent"},
            {"op": "remove", "id": "tool-subagent-control"},
            {"op": "remove", "id": "tool-jobs"},
            {"op": "remove", "id": "tool-bash"},
            {"op": "remove", "id": "tool-questions"},
            {"op": "remove", "id": "tool-todo"},
            {"op": "remove", "id": "tool-goal"},
            {"op": "remove", "id": "tool-agent-team"},
            {"op": "replace", "id": "application", "plugin": "probe"},
        ])
        async with open_application(spec) as app:
            initial = await app.invoke("list", None)
            assert await app.invoke("mutate", None) == initial
            assert [item["name"] for item in initial] == ["apple", "zebra"]
            for item in initial:
                assert item["description"] == "探针"
                assert item["input_schema"] == {"type": "object", "required": []}
                assert item["executor"] == {"module": "tools.probe", "export": "run"}

    asyncio.run(asyncio.wait_for(run(), timeout=5))


def run_lua(case):
    executable = os.environ.get("DSH_LUA54") or shutil.which("lua5.4")
    assert executable, "请安装 Lua 5.4 或设置 DSH_LUA54"
    assert "Lua 5.4" in subprocess.check_output([executable, "-v"], text=True, stderr=subprocess.STDOUT)
    subprocess.run([executable, str(ROOT / "tests/unit/test_tool_registry.lua"), case], cwd=ROOT,
                   env=os.environ | {"LUA_PATH": "./lua/?.lua;./lua/?/init.lua;;"}, check=True, timeout=5)


def test_ac_tl_006():
    run_lua("scopes")


def test_ac_tl_007():
    run_lua("lifecycle")


def preview_calls(*names):
    return {"kind": "tool_calls", "calls": [
        {"id": name, "name": "read_file", "arguments": {"name": name}}
        for name in names
    ]}


async def parallel_round(workspace, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    pids = set()
    running = set()
    requests = []
    exchange = ToolProcesses._exchange

    async def track(self, process, request, operation):
        pids.add(process.pid)
        return await exchange(self, process, request, operation)

    async def hold(self, operation, arguments):
        running.add(arguments["name"])
        if len(running) == 2:
            entered.set()
        if arguments["name"] == "first":
            await release.wait()
        else:
            await entered.wait()
        return self.capability(operation, arguments)

    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            yield preview_calls("first", "second")
        else:
            yield "预览完成"

    monkeypatch.setattr(ToolProcesses, "_exchange", track)
    monkeypatch.setattr(ToolProcesses, "apply", hold)
    (workspace / "first").write_text("甲" * 210, encoding="utf-8")
    (workspace / "second").write_text("乙", encoding="utf-8")
    async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
        handle = await app.start_turn(RunInput("同时预览两个文件"))
        seen = []
        try:
            await asyncio.wait_for(entered.wait(), 3)
            async for frame in handle.frames():
                if frame["kind"] != "tool_result":
                    continue
                seen.append(frame["call_id"])
                release.set()
        finally:
            release.set()
        result = await handle.result()
        assert result["state"] == "succeeded"
    return pids, seen, [m for m in requests[1]["messages"] if m["role"] == "tool"], result


def test_ac_tl_001(tmp_path, monkeypatch):
    pids, seen, _, _ = asyncio.run(parallel_round(tmp_path, monkeypatch))
    assert len(pids) == 2
    assert seen == ["second", "first"]


def test_ac_tl_002(tmp_path, monkeypatch):
    _, seen, results, _ = asyncio.run(parallel_round(tmp_path, monkeypatch))
    assert seen == ["second", "first"]
    assert [message["tool_call_id"] for message in results] == ["first", "second"]
    assert [message["result"]["value"]["text"] for message in results] == ["甲" * 210, "乙"]


def test_ac_cl_017(tmp_path, monkeypatch):
    pids, _, _, result = asyncio.run(parallel_round(tmp_path, monkeypatch))
    assert len(pids) == 2
    trace = result["trace"]
    first, second = trace["tool_calls"]
    assert [item["call_id"] for item in (first, second)] == ["first", "second"]
    for item in (first, second):
        assert {"call_id", "name", "queued_ms", "start_ms", "queue_duration_ms", "duration_ms", "step", "call_seq", "result_seq"} <= set(item)
        assert item["name"] == "read_file"
        assert 0 <= item["queued_ms"] <= item["start_ms"]
        assert abs(item["queue_duration_ms"] - (item["start_ms"] - item["queued_ms"])) <= 1
        assert item["duration_ms"] > 0
    assert "first_text_ms" not in trace["model_steps"][0]
    assert "first_text_ms" in trace["model_steps"][1]
    first_end = first["start_ms"] + first["duration_ms"]
    second_end = second["start_ms"] + second["duration_ms"]
    assert max(first["start_ms"], second["start_ms"]) < second_end <= first_end + 1
    assert first_end <= trace["model_steps"][1]["start_ms"] <= trace["duration_ms"]


def cancelled_round(tmp_path, monkeypatch):
    async def run():
        entered = asyncio.Event()
        running, processes = [], []
        exchange = ToolProcesses._exchange

        async def track(self, process, request, operation):
            processes.append(process)
            return await exchange(self, process, request, operation)

        async def hold(self, operation, arguments):
            running.append(arguments["name"])
            if len(running) == 2:
                entered.set()
            await asyncio.Future()

        async def model(_):
            yield preview_calls("first", "second", "queued")

        monkeypatch.setattr(ToolProcesses, "_exchange", track)
        monkeypatch.setattr(ToolProcesses, "apply", hold)
        async with open_application(ApplicationSpec(
            model_transport=model, workspace=tmp_path, max_parallel_tool_calls=2,
        )) as app:
            handle = await app.start_turn(RunInput("取消排队的文件预览"))
            await asyncio.wait_for(entered.wait(), 3)
            assert await app.cancel_turn(handle.session_id, handle.turn_id)
            result = await asyncio.wait_for(handle.result(), 3)
            frames = [frame async for frame in handle.frames()]
            assert result["state"] == "cancelled"
            assert len(processes) == 2 and all(process.returncode is not None for process in processes)
            assert set(running) == {"first", "second"}
            assert [frame["call_id"] for frame in frames if frame["kind"] == "tool_queued"] == ["first", "second", "queued"]
            results = {frame["call_id"]: frame["result"]["state"] for frame in frames if frame["kind"] == "tool_result"}
            assert results == dict.fromkeys(("first", "second", "queued"), "cancelled")
            assert len([frame for frame in frames if frame["kind"] == "tool_result"]) == 3
            return result

    return asyncio.run(run())


def test_ac_tl_003(tmp_path, monkeypatch):
    cancelled_round(tmp_path, monkeypatch)


def test_ac_tl_004(tmp_path, monkeypatch):
    async def run():
        from dsh_lua.application.turn import TurnDriver
        entered = asyncio.Event()
        home = tmp_path.parent / (tmp_path.name + "-history")
        drivers = []
        next_tool = TurnDriver._next_tool

        async def hold(self, operation, arguments):
            entered.set()
            await asyncio.Event().wait()

        async def track(self):
            drivers.append(self)
            return await next_tool(self)

        async def model(_):
            yield preview_calls("late")

        monkeypatch.setattr(ToolProcesses, "apply", hold)
        monkeypatch.setattr(TurnDriver, "_next_tool", track)
        async with open_application(ApplicationSpec(project_home=home, workspace=tmp_path, model_transport=model)) as app:
            handle = await app.start_turn(RunInput("取消后的迟到结果不再结算"))
            await asyncio.wait_for(entered.wait(), 5)
            await app.cancel_turn(handle.session_id, handle.turn_id)
            assert (await handle.result())["state"] == "cancelled"
            project = (await app.invoke("project_info", {}))["project_id"]
            before = await app.invoke("read_session", {"project_id": project, "session_id": handle.session_id})
            async def late():
                return {"state": "succeeded", "value": {"text": "迟到正文"}}
            job = asyncio.create_task(late())
            await job
            from dsh_lua.application.trace import ExecutionTiming
            timing = ExecutionTiming()
            drivers[-1].jobs[job] = "late", timing
            received = await drivers[-1]._next_tool()
            assert received["result"]["state"] == "succeeded"
            after = await app.invoke("read_session", {"project_id": project, "session_id": handle.session_id})
            assert after == before
        async with open_application(ApplicationSpec(project_home=home, profile="history")) as reader:
            stored = await reader.invoke("read_session", {"project_id": project, "session_id": handle.session_id})
        results = [event for event in stored["events"] if event["kind"] == "tool_result" and event["call_id"] == "late"]
        assert len(results) == 1 and results[0]["result"]["state"] == "cancelled"

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_cl_018(tmp_path, monkeypatch):
    trace = cancelled_round(tmp_path, monkeypatch)["trace"]
    started, other, queued = trace["tool_calls"]
    assert [item["call_id"] for item in (started, other, queued)] == ["first", "second", "queued"]
    for item in (started, other):
        assert item["duration_ms"] > 0
        assert item["start_ms"] + item["duration_ms"] <= trace["duration_ms"]
    assert {"call_id", "name", "queued_ms", "state", "call_seq", "result_seq", "step"} <= set(queued)
    assert not {"start_ms", "duration_ms", "queue_duration_ms"} & set(queued)
    assert 0 <= queued["queued_ms"] <= trace["duration_ms"]


def file_request(operation, arguments):
    entry = {"read_file": "read", "edit_file": "edit"}[operation]
    return {"id": "file_probe", "name": operation, "arguments": arguments,
            "executor": {"module": "tools.workspace", "export": entry}}


def test_ac_tl_008(tmp_path):
    async def run():
        text = "完整文件：你好🌏\n" * 300
        (tmp_path / "long.txt").write_text(text, encoding="utf-8")
        requests = []

        async def model(request):
            requests.append(request)
            if len(requests) == 1:
                names = {tool["name"] for tool in request["tools"]}
                assert "read_file" in names and "preview_text" not in names
                yield {"kind": "tool_calls", "calls": [{"id": "read_full", "name": "read_file", "arguments": {"name": "long.txt"}}]}
            else:
                result = next(item for item in reversed(request["messages"]) if item["role"] == "tool")["result"]
                assert result == {"state": "succeeded", "value": {
                    "text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
                }}
                yield "已完整读取"

        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            handle = await app.start_turn(RunInput("读取完整文本"))
            assert (await handle.result())["state"] == "succeeded"
        (tmp_path / "empty.txt").touch()
        executor = ToolProcesses(tmp_path, "read-only")
        try:
            empty = await executor.run(file_request("read_file", {"name": "empty.txt"}), nullcontext())
            assert empty["value"] == {"text": "", "sha256": hashlib.sha256(b"").hexdigest()}
            assert executor.capabilities()["read_file"] == "read" and "edit_file" not in executor.capabilities()
            assert "preview_text" not in executor.capabilities()
        finally:
            await executor.aclose()

    asyncio.run(asyncio.wait_for(run(), 10))


def test_ac_tl_009(tmp_path):
    async def run():
        original = "标题\r\n唯一内容🌏\r\n结尾\r\n"
        target = tmp_path / "todo.html"
        target.write_bytes(original.encode())
        target.chmod(0o640)
        results = []

        async def model(request):
            count = len(results)
            if count == 0:
                results.append(True)
                yield {"kind": "tool_calls", "calls": [{"id": "read_before_edit", "name": "read_file", "arguments": {"name": "todo.html"}}]}
            elif count == 1:
                value = next(item for item in reversed(request["messages"]) if item["role"] == "tool")["result"]["value"]
                assert value["text"] == original
                results.append(True)
                yield {"kind": "tool_calls", "calls": [{"id": "edit_existing", "name": "edit_file", "arguments": {
                    "name": "todo.html", "old_text": "唯一内容🌏", "new_text": "新功能：清理已完成🌏", "expected_sha256": value["sha256"],
                }}]}
            else:
                changed = original.replace("唯一内容🌏", "新功能：清理已完成🌏")
                assert next(item for item in reversed(request["messages"]) if item["role"] == "tool")["result"] == {"state": "succeeded", "value": {
                    "name": "todo.html", "sha256": hashlib.sha256(changed.encode()).hexdigest(),
                }}
                yield "已编辑"

        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path, permission_mode="workspace-write")) as app:
            handle = await app.start_turn(RunInput("读取并修改已有网页"))
            assert (await handle.result())["state"] == "succeeded"
        assert target.read_bytes() == original.replace("唯一内容🌏", "新功能：清理已完成🌏").encode()
        assert target.stat().st_mode & 0o777 == 0o640
        assert not list(tmp_path.glob(".dsh-*.tmp"))

    asyncio.run(asyncio.wait_for(run(), 10))


def test_ac_tl_010(tmp_path):
    async def run():
        target = tmp_path / "target.txt"
        original = "repeat/repeat/unique"
        target.write_text(original, encoding="utf-8")
        digest = hashlib.sha256(original.encode()).hexdigest()
        writer = ToolProcesses(tmp_path, "workspace-write")
        reader = ToolProcesses(tmp_path, "read-only")
        try:
            cases = [("", "new", digest, "invalid_tool_arguments"),
                     ("missing", "new", digest, "edit_not_found"),
                     ("repeat", "new", digest, "edit_ambiguous"),
                     ("unique", "unique", digest, "edit_no_change"),
                     ("unique", "new", "0" * 64, "file_changed")]
            for old, new, expected, code in cases:
                arguments = {"name": "target.txt", "old_text": old, "new_text": new, "expected_sha256": expected}
                outcome = await writer.run(file_request("edit_file", arguments), nullcontext())
                assert outcome == {"state": "failed", "code": code}
                assert target.read_bytes() == original.encode()
            arguments = {"name": "target.txt", "old_text": "unique", "new_text": "changed", "expected_sha256": digest}
            assert await reader.run(file_request("edit_file", arguments), nullcontext()) == {"state": "failed", "code": "permission_denied"}
            outside = tmp_path.parent / (tmp_path.name + "-outside.txt")
            outside.write_text(original, encoding="utf-8")
            (tmp_path / "link.txt").symlink_to(outside)
            os.link(outside, tmp_path / "hard.txt")
            for name in ("../" + outside.name, "link.txt", "hard.txt", ".hidden"):
                outcome = await writer.run(file_request("edit_file", arguments | {"name": name}), nullcontext())
                assert outcome["state"] == "failed", name
            assert outside.read_text() == original
            assert not list(tmp_path.glob(".dsh-*.tmp"))
        finally:
            await writer.aclose()
            await reader.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_011(tmp_path, monkeypatch):
    async def run():
        target = tmp_path / "target.txt"
        original = "original"
        target.write_text(original)
        digest = hashlib.sha256(original.encode()).hexdigest()
        writer = ToolProcesses(tmp_path, "workspace-write")
        try:
            arguments = {"name": "target.txt", "old_text": original, "new_text": "updated", "expected_sha256": digest}
            outcomes = await asyncio.gather(*(writer.run(file_request("edit_file", arguments), nullcontext()) for _ in range(2)))
            assert sorted(value["state"] for value in outcomes) == ["failed", "succeeded"]
            assert next(value for value in outcomes if value["state"] == "failed")["code"] == "file_changed"
            assert target.read_text() == "updated"
            apply = ToolProcesses.apply
            for replacement in (False, True):
                target.write_text(original)
                async def change_after_read(self, operation, payload):
                    result = await apply(self, operation, payload)
                    if operation == "read_file":
                        if replacement:
                            other = tmp_path / "replacement.txt"
                            other.write_text(original)
                            other.replace(target)
                        else:
                            target.write_text("external change")
                    return result
                monkeypatch.setattr(ToolProcesses, "apply", change_after_read)
                outcome = await writer.run(file_request("edit_file", arguments), nullcontext())
                assert outcome == {"state": "failed", "code": "file_changed"}
                assert target.read_text() == (original if replacement else "external change")
            assert not list(tmp_path.glob(".dsh-*.tmp"))
        finally:
            await writer.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_013(tmp_path):
    async def run():
        picture = b'\xff\xd8\xffpicture\xff\xd9'
        (tmp_path / 'valid.jpg').write_bytes(picture)
        (tmp_path / 'invalid.jpg').write_text('不是图片')
        outside = tmp_path.parent / (tmp_path.name + '-external.jpg')
        outside.write_bytes(picture)
        (tmp_path / 'linked.jpg').symlink_to(outside)
        os.link(outside, tmp_path / 'hard.jpg')
        executor = ToolProcesses(tmp_path, 'read-only')
        other = ToolProcesses(tmp_path.parent, 'read-only')
        try:
            assert executor.capabilities()['read_image'] == 'read'
            for name in ('../' + outside.name, 'linked.jpg', 'hard.jpg', 'invalid.jpg', '.hidden.jpg'):
                request = {'id': 'image', 'name': 'read_image', 'arguments': {'file_path': name},
                           'executor': {'module': 'tools.workspace', 'export': 'image'}}
                outcome = await executor.run(request, nullcontext())
                assert outcome['state'] == 'failed', name
                assert 'images' not in outcome
            request['arguments']['file_path'] = 'valid.jpg'
            valid = await executor.run(request, nullcontext())
            assert valid['state'] == 'succeeded' and valid['images'][0]['size_bytes'] == len(picture)
            assert (await other.run(request, nullcontext()))['state'] == 'failed'
        finally:
            await executor.aclose()
            await other.aclose()

        calls = []
        async def model(request):
            calls.append(request)
            if len(calls) == 1:
                yield {'kind': 'tool_calls', 'calls': [{'id': 'over_budget', 'name': 'read_image',
                       'arguments': {'file_path': 'valid.jpg'}}]}
            else:
                returned = next(item for item in reversed(request['messages']) if item['role'] == 'tool')
                assert returned['result'] == {'state': 'failed', 'code': 'image_budget_exceeded'}
                assert 'images' not in returned
                yield '拒绝超限'
        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            handle = await app.start_turn(RunInput('验收图片预算', images=(ImageInput(picture),) * 8))
            assert (await handle.result())['state'] == 'succeeded'
        assert len(calls) == 2
        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            try:
                await app.start_turn(RunInput('不应接纳', images=(ImageInput(picture),) * 9))
            except ApplicationError as error:
                assert error.code == 'image_budget_exceeded'
            else:
                raise AssertionError('超量图片不应接纳')
        assert len(calls) == 2

    asyncio.run(asyncio.wait_for(run(), 20))


def test_ac_cl_022(tmp_path, monkeypatch):
    async def run():
        events, previews = [], []
        from dsh_lua.application.turn import TurnDriver
        publish = TurnDriver.publish

        def capture(self, frame):
            if frame['kind'] != 'preview':
                events.append(frame.copy())
            else:
                previews.append(frame.copy())
            return publish(self, frame)

        monkeypatch.setattr(TurnDriver, 'publish', capture)
        count = 0
        async def model(_):
            nonlocal count
            count += 1
            if count == 1:
                yield preview_calls('unknown')
            else:
                yield '完成'
        source = '''
local catalog = require('profiles.backend')
catalog.plugins.reader = { inject = {session = true}, setup = function(ctx)
    ctx:provide('application', function(operation, input)
        return ctx.session.project(input)
    end)
end }
return catalog
'''
        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            first = await app.start_turn(RunInput('首次'))
            result = await first.result()
            assert result['state'] == 'succeeded'
            first_events = list(events)
            second = await app.start_turn(RunInput('继续', session_id=first.session_id))
            await second.result()
            assert events[len(first_events)]['seq'] == first_events[-1]['seq'] + 1
            replay_spec = ApplicationSpec(catalog_source=source, caller_overlay=[{'op': 'replace', 'id': 'application', 'plugin': 'reader'}])
            async with open_application(replay_spec) as reader:
                assert await reader.invoke('project', first_events) == result['trace']
            assert all(record['turn_id'] == first.turn_id for record in result['trace']['records'])
        denied = ApplicationSpec(catalog_source="""
local catalog = require('profiles.backend')
catalog.plugins.deny = {setup = function(ctx) ctx:provide('permission_policy', function() return 'deny' end) end}
return catalog
""", caller_overlay=[{'op': 'replace', 'id': 'permission-policy', 'plugin': 'deny'}])
        async with open_application(denied) as app:
            result = await (await app.start_turn(RunInput('拒绝'))).result()
            assert result['state'] == 'failed'
            assert result['trace']['model_steps'][0]['state'] == 'failed'
            assert 'duration_ms' not in result['trace']['model_steps'][0]
            assert result['trace']['tool_calls'] == []
            assert any(record.get('decision') == 'deny' for record in result['trace']['records'])

    asyncio.run(asyncio.wait_for(run(), 12))
    result = cancelled_round(tmp_path, monkeypatch)
    assert result['trace']['state'] == 'cancelled'
    assert result['trace']['tool_calls'][-1]['state'] == 'cancelled'
    assert 'start_ms' not in result['trace']['tool_calls'][-1]


def test_ac_tl_027(tmp_path):
    async def run():
        nested = tmp_path / "pkg" / "src"
        nested.mkdir(parents=True)
        text = "notifySettlement\n"
        (nested / "manager.ts").write_text(text, encoding="utf-8")
        outside = tmp_path.parent / (tmp_path.name + "-outside.ts")
        outside.write_text("secret", encoding="utf-8")
        (tmp_path / "escape").symlink_to(outside)
        (nested / "linked.ts").symlink_to(outside)
        os.link(outside, nested / "hard.ts")
        (nested / ".hidden.ts").write_text(text, encoding="utf-8")
        reader = ToolProcesses(tmp_path, "read-only")
        try:
            outcome = await reader.run(file_request("read_file", {"name": "pkg/src/manager.ts"}), nullcontext())
            assert outcome == {"state": "succeeded", "value": {
                "text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
            }}
            for name in ("../" + outside.name, "pkg/../" + outside.name, "pkg/src/../../" + outside.name,
                         "escape", "pkg/src/linked.ts", "pkg/src/hard.ts", "pkg/src/.hidden.ts",
                         ".hidden/manager.ts", "/etc/passwd", "pkg\\src\\manager.ts", "pkg//src/manager.ts"):
                failed = await reader.run(file_request("read_file", {"name": name}), nullcontext())
                assert failed["state"] == "failed", name
            assert (nested / "manager.ts").read_text(encoding="utf-8") == text
            assert outside.read_text(encoding="utf-8") == "secret"
        finally:
            await reader.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_028(tmp_path):
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
    )

    async def run():
        nested = tmp_path / "pkg" / "src"
        nested.mkdir(parents=True)
        text = "notifySettlement\n"
        (nested / "manager.ts").write_text(text, encoding="utf-8")
        (nested / "dot.png").write_bytes(png)
        outside = tmp_path / "outside.ts"
        outside.write_text("secret", encoding="utf-8")
        (nested / "linked.ts").symlink_to(outside)
        writer = ToolProcesses(tmp_path, "workspace-write")
        try:
            created = await writer.run({
                "id": "create", "name": "create_file",
                "arguments": {"name": "pkg/src/new.txt", "text": "新建"},
                "executor": {"module": "tools.workspace", "export": "create"},
            }, nullcontext())
            assert created["state"] == "succeeded"
            assert (nested / "new.txt").read_text(encoding="utf-8") == "新建"
            missing = await writer.run({
                "id": "missing", "name": "create_file",
                "arguments": {"name": "pkg/missing/new.txt", "text": "不建目录"},
                "executor": {"module": "tools.workspace", "export": "create"},
            }, nullcontext())
            assert missing["state"] == "failed"
            assert not (tmp_path / "pkg" / "missing").exists()
            digest = hashlib.sha256(text.encode()).hexdigest()
            edited = await writer.run(file_request("edit_file", {
                "name": "pkg/src/manager.ts", "old_text": text, "new_text": "changed\n",
                "expected_sha256": digest,
            }), nullcontext())
            assert edited["state"] == "succeeded"
            assert (nested / "manager.ts").read_text(encoding="utf-8") == "changed\n"
            image = await writer.run({
                "id": "image", "name": "read_image", "arguments": {"file_path": "pkg/src/dot.png"},
                "executor": {"module": "tools.workspace", "export": "image"},
            }, nullcontext())
            assert image["state"] == "succeeded"
            assert image["value"]["images"][0]["sha256"] == hashlib.sha256(png).hexdigest()
            for name in ("../outside.ts", "pkg/src/linked.ts", "pkg/src/.hidden.ts", "/etc/passwd"):
                for operation, field, export in (
                    ("create_file", "name", "create"),
                    ("read_image", "file_path", "image"),
                ):
                    arguments = {field: name, "text": "禁止"} if operation == "create_file" else {field: name}
                    failed = await writer.run({
                        "id": "bad", "name": operation, "arguments": arguments,
                        "executor": {"module": "tools.workspace", "export": export},
                    }, nullcontext())
                    assert failed["state"] == "failed", (operation, name)
            assert outside.read_text(encoding="utf-8") == "secret"
        finally:
            await writer.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_030(tmp_path):
    async def run():
        nested = tmp_path / "pkg" / "src"
        nested.mkdir(parents=True)
        (nested / "manager.lua").write_text("notifySettlement\n", encoding="utf-8")
        docs = tmp_path / "docs" / "designs"
        docs.mkdir(parents=True)
        (tmp_path / "docs" / "task.md").write_text("task\n", encoding="utf-8")
        (docs / "index.md").write_text("index\n", encoding="utf-8")
        hidden = tmp_path / ".secret"
        hidden.mkdir()
        (hidden / "hidden.lua").write_text("notifySettlement\n", encoding="utf-8")
        outside = tmp_path.parent / (tmp_path.name + "-out.lua")
        outside.write_text("secret-outside\n", encoding="utf-8")
        (nested / "linked.lua").symlink_to(outside)
        reader = ToolProcesses(tmp_path, "read-only")
        try:
            listed = await reader.run({
                "id": "glob", "name": "glob", "arguments": {"pattern": "**/*.lua"},
                "executor": {"module": "tools.workspace", "export": "glob"},
            }, nullcontext())
            assert listed["state"] == "succeeded"
            assert listed["value"]["paths"] == ["pkg/src/manager.lua"]
            nested = await reader.run({
                "id": "nested", "name": "glob", "arguments": {"pattern": "docs/**", "path": "."},
                "executor": {"module": "tools.workspace", "export": "glob"},
            }, nullcontext())
            assert nested["state"] == "succeeded"
            assert nested["value"]["paths"] == ["docs/designs/index.md", "docs/task.md"]
            rejected = await reader.run({
                "id": "bad", "name": "glob", "arguments": {"pattern": "../out.lua"},
                "executor": {"module": "tools.workspace", "export": "glob"},
            }, nullcontext())
            assert rejected["state"] == "failed"
            assert outside.read_text(encoding="utf-8") == "secret-outside\n"
        finally:
            await reader.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_031(tmp_path):
    async def run():
        nested = tmp_path / "pkg" / "src"
        nested.mkdir(parents=True)
        (nested / "manager.lua").write_text("head\nnotifySettlement\n", encoding="utf-8")
        outside = tmp_path.parent / (tmp_path.name + "-out.lua")
        outside.write_text("secret-outside\n", encoding="utf-8")
        (nested / "linked.lua").symlink_to(outside)
        reader = ToolProcesses(tmp_path, "read-only")
        try:
            found = await reader.run({
                "id": "grep", "name": "grep", "arguments": {"pattern": "notifySettlement", "path": "pkg"},
                "executor": {"module": "tools.workspace", "export": "grep"},
            }, nullcontext())
            assert found["state"] == "succeeded"
            assert found["value"]["matches"] == [{
                "path": "pkg/src/manager.lua", "line": 2, "text": "notifySettlement",
            }]
            assert "secret-outside" not in str(found)
        finally:
            await reader.aclose()

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_032(tmp_path):
    async def run():
        directory = tmp_path / "pkg"
        directory.mkdir()
        (directory / "note.txt").write_text("anchor-line\n", encoding="utf-8")
        seen = []

        async def model(request):
            seen.append(request)
            if len(seen) == 1:
                yield {"kind": "tool_calls", "calls": [
                    {"id": "list", "name": "glob", "arguments": {"pattern": "pkg/*.txt"}},
                    {"id": "find", "name": "grep", "arguments": {"pattern": "anchor-line", "path": "pkg"}},
                ]}
                return
            results = {item["tool_call_id"]: item["result"]
                       for item in request["messages"] if item["role"] == "tool"}
            assert results["list"] == {"state": "succeeded", "value": {"paths": ["pkg/note.txt"], "truncated": False}}
            assert results["find"] == {"state": "succeeded", "value": {"matches": [
                {"path": "pkg/note.txt", "line": 1, "text": "anchor-line"},
            ], "truncated": False}}
            yield "找到了"

        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            handle = await app.start_turn(RunInput("查找"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_049(tmp_path, monkeypatch):
    async def run():
        directory = tmp_path / "pkg"
        directory.mkdir()
        (directory / "note.txt").write_text("anchor-line\n", encoding="utf-8")
        events = []
        from dsh_lua.application.turn import TurnDriver
        publish = TurnDriver.publish

        def capture(self, frame):
            events.append(frame.copy())
            return publish(self, frame)

        monkeypatch.setattr(TurnDriver, "publish", capture)
        seen = []

        async def model(request):
            seen.append(request)
            if len(seen) == 1:
                yield {"kind": "tool_calls", "calls": [
                    {"id": "list", "name": "glob", "arguments": {"pattern": "pkg/*.txt", "path": "pkg"}},
                    {"id": "all", "name": "glob", "arguments": {"pattern": "pkg/*.txt"}},
                    {"id": "dot", "name": "glob", "arguments": {"pattern": "**/*.txt", "path": "."}},
                    {"id": "slash", "name": "glob", "arguments": {"pattern": "**/*.txt", "path": "./"}},
                    {"id": "empty", "name": "grep", "arguments": {"pattern": "anchor-line", "path": ""}},
                    {"id": "find", "name": "grep", "arguments": {"pattern": "anchor-line", "path": "pkg/note.txt"}},
                ]}
                return
            yield "找到了"

        async with open_application(ApplicationSpec(model_transport=model, workspace=tmp_path)) as app:
            handle = await app.start_turn(RunInput("查找"))
            assert (await handle.result())["state"] == "succeeded"
        expected = {
            "list": "pkg 中 pkg/*.txt",
            "all": "pkg/*.txt",
            "dot": "**/*.txt",
            "slash": "**/*.txt",
            "empty": "anchor-line",
            "find": "pkg/note.txt 中 anchor-line",
        }
        started = {event["call_id"]: event["display"] for event in events if event.get("kind") == "tool_started"}
        finished = {event["call_id"]: event["display"] for event in events if event.get("kind") == "tool_result"}
        assert started == expected
        assert finished == expected

    asyncio.run(asyncio.wait_for(run(), 15))


def test_ac_tl_033(tmp_path):
    workspace = tmp_path / "workspace"
    project = workspace / ".dsh" / "skills" / "demo"
    agents = workspace / ".agents" / "skills" / "demo"
    other = workspace / ".agents" / "skills" / "other"
    legacy = workspace / ".claude" / "skills" / "legacy"
    project.mkdir(parents=True)
    agents.mkdir(parents=True)
    other.mkdir(parents=True)
    legacy.mkdir(parents=True)
    project.joinpath("SKILL.md").write_text("工作区技能正文", encoding="utf-8")
    agents.joinpath("SKILL.md").write_text("不应读到的同名正文", encoding="utf-8")
    other.joinpath("SKILL.md").write_text("另一技能", encoding="utf-8")
    legacy.joinpath("SKILL.md").write_text("旧目录正文", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("区外", encoding="utf-8")
    linked = workspace / ".dsh" / "skills" / "linked"
    linked.symlink_to(outside.parent)
    (workspace / ".env").write_text("秘密", encoding="utf-8")

    async def run():
        reader = ToolProcesses(workspace, "read-only")
        try:
            chosen = reader.capability("read_skill", {"name": "demo"})
            assert chosen == {"state": "succeeded", "value": {
                "name": "demo", "path": ".dsh/skills/demo/SKILL.md", "text": "工作区技能正文",
            }}
            assert reader.capability("read_skill", {"name": "other"})["value"]["text"] == "另一技能"
            for name in ("linked", "legacy", "../outside", ".env", "demo/SKILL.md", ""):
                assert reader.capability("read_skill", {"name": name})["state"] == "failed"
        finally:
            await reader.aclose()
        seen = []

        async def model(request):
            seen.append(request)
            if len(seen) == 1:
                yield {"kind": "tool_calls", "calls": [
                    {"id": "skill", "name": "read_skill", "arguments": {"name": "demo"}},
                ]}
                return
            result = next(item["result"] for item in request["messages"] if item["role"] == "tool")
            assert result["value"] == {
                "name": "demo", "path": ".dsh/skills/demo/SKILL.md", "text": "工作区技能正文",
            }
            yield "读过了"

        async with open_application(ApplicationSpec(model_transport=model, workspace=workspace)) as app:
            handle = await app.start_turn(RunInput("读技能"))
            assert (await handle.result())["state"] == "succeeded"

    asyncio.run(asyncio.wait_for(run(), 15))


def test_workspace_policy_rejects_escape_and_overwrite(tmp_path):
    asyncio.run(workspace_policy_rejects_escape_and_overwrite(tmp_path))


async def workspace_policy_rejects_escape_and_overwrite(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("不应读取或修改", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    (workspace / "existing.txt").write_text("保留", encoding="utf-8")
    (workspace / ".env").write_text("不公开", encoding="utf-8")
    reader = ToolProcesses(workspace, "read-only")
    writer = ToolProcesses(workspace, "workspace-write")
    try:
        assert reader.capability("create_file", {"name": "new.txt", "text": "禁止"})["code"] == "permission_denied"
        for name in ("../outside.txt", "link.txt", ".env"):
            assert writer.capability("read_file", {"name": name})["state"] == "failed"
        for name in ("../outside.txt", "link.txt", "existing.txt"):
            assert writer.capability("create_file", {"name": name, "text": "禁止"})["state"] == "failed"
        assert writer.capability("create_file", {"name": "new.txt", "text": "通用文本"})["state"] == "succeeded"
        assert (workspace / "new.txt").read_text(encoding="utf-8") == "通用文本"
        assert (workspace / "existing.txt").read_text(encoding="utf-8") == "保留"
        assert outside.read_text(encoding="utf-8") == "不应读取或修改"
    finally:
        await reader.aclose()
        await writer.aclose()
