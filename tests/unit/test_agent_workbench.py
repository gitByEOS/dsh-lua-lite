"""安装版工作台的默认路径、入口参数和静态资源。"""

import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

from dsh_lua.channels import agent_workbench


def test_default_cli_uses_the_running_environment(tmp_path, monkeypatch):
    interpreter = tmp_path / "environment" / "bin" / "python"
    monkeypatch.setattr(sys, "executable", str(interpreter))
    args = agent_workbench._parser().parse_args([])
    assert args.cli == interpreter.with_name("dsh-lua")
    assert args.workspace == Path.cwd()
    assert args.logs == Path(".claude/agent-workbench")


def test_explicit_paths_do_not_fall_back(tmp_path):
    args = agent_workbench._parser().parse_args([
        "--cli", str(tmp_path / "custom-cli"), "--workspace", str(tmp_path), "--port", "0",
    ])
    assert args.cli == tmp_path / "custom-cli" and args.workspace == tmp_path
    with pytest.raises(FileNotFoundError):
        agent_workbench.Manager(args.cli, args.workspace, tmp_path / "logs")


def test_page_is_an_installed_package_resource():
    assert "site-packages" in Path(agent_workbench.__file__).resolve().parts
    page = agent_workbench.PAGE.read_text(encoding="utf-8")
    assert "Agent工作台" in page and "AgentWorkbench" in page
    assert "X-Agent-Workbench" in page and "dsh-lua-workbench" in page
    assert "tests/e2e/loop_debug" not in page and "LoopDebug" not in page


def test_ac_aw_011():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script, "网页缺少实际投影代码"
    assert "scheduleWatch" in source and "isReplay" in source
    code = """
const {latestRun}=AgentWorkbench;
const finished={run_id:"old",state:"finished"};
const newer={run_id:"new",state:"finished"};
const active={run_id:"now",state:"running"};
const stopping={run_id:"stop",state:"stopping"};
if (latestRun(null)!==null||latestRun([])!==null) throw new Error("empty");
if (latestRun([finished,newer]).run_id!=="new") throw new Error("newest");
if (latestRun([finished,active,newer]).run_id!=="now") throw new Error("running");
if (latestRun([newer,stopping]).run_id!=="stop") throw new Error("stopping");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_012():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and 'classList.toggle("cache-loss"' in source
    code = r"""
const assert=require('node:assert/strict');
const {Store,annotateUsage}=AgentWorkbench;
const usage=(cache)=>({input_tokens:1000,output_tokens:80,total_tokens:1080,input_includes_cache:true,...cache===undefined?{}:{cache_read_input_tokens:cache}});
const zeroInput={input_tokens:0,output_tokens:0,total_tokens:0,input_includes_cache:true,cache_read_input_tokens:0};
const store=new Store();
const feed=(session,inputSeq,outputSeq,cache,purpose)=>{
  store.ingest({kind:'event',event:{kind:'model_input',session_id:session,seq:inputSeq,purpose:purpose||'conversation',messages:[]}});
  const output={kind:'model_output',session_id:session,seq:outputSeq,source_event_seqs:[inputSeq]};
  if(cache!=='missing') output.usage=cache==='zero-input'?zeroInput:usage(cache);
  store.ingest({kind:'event',event:output});
};
feed('root',2,3,750);
feed('root',4,5,0);
feed('root',6,7,1000);
feed('root',8,9,'missing');
feed('root',10,11,'zero-input');
feed('child',1,2,0);
feed('root',12,13,0,'compaction');
const snap=seq=>[...store.snapshots.values()].find(item=>item.event.session_id==='root'&&item.event.seq===seq);
const child=[...store.snapshots.values()].find(item=>item.event.session_id==='child');
assert.equal(annotateUsage(store,snap(2)).loss,false);
assert.equal(annotateUsage(store,snap(2)).text,'入1k 出80 缓750·75%');
const drop=annotateUsage(store,snap(4));
assert.equal(drop.loss,true);
assert.equal(drop.text,'入1k 出80 缓0·0% 丢失750');
assert.ok(drop.title.includes('下降750 token'));
assert.equal(annotateUsage(store,snap(6)).loss,false);
assert.equal(annotateUsage(store,snap(8)).text,'用量—');
assert.equal(annotateUsage(store,snap(8)).loss,false);
const afterGap=annotateUsage(store,snap(10));
assert.equal(afterGap.loss,true);
assert.equal(afterGap.text,'入0 出0 缓0·— 丢失1k');
assert.equal(annotateUsage(store,child).loss,false);
assert.equal(annotateUsage(store,child).text,'入1k 出80 缓0·0%');
assert.equal(annotateUsage(store,snap(12)).loss,false);
const replay=new Store();
replay.ingestLines(store.serialize());
const replayDrop=[...replay.snapshots.values()].find(item=>item.event.session_id==='root'&&item.event.seq===4);
assert.equal(annotateUsage(replay,replayDrop).text,drop.text);
const losses=AgentWorkbench.cacheLosses(store);
assert.equal(losses.length,2);
assert.deepEqual(losses.map(item=>item.usage.lost),[750,1000]);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_013():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import json
    import socket
    import threading

    assert agent_workbench.model_names({"models": [
        {"name": "gpt-6.1-terra"}, {"name": "gpt-6.1-terra"}, {"name": "bad name"},
        {"name": ""}, "nope", {"name": "qwen3.8-flash"},
    ]}) == ["gpt-6.1-terra", "qwen3.8-flash"]
    with pytest.raises(agent_workbench.RequestError):
        agent_workbench.fetch_model_names("http://example.com/models")

    class Tags(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"models": [{"name": "gpt-6.1-terra"}, {"name": "gpt-6-luna"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class V6(HTTPServer):
        address_family = socket.AF_INET6

    server = V6(("::1", 0), Tags)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        names = agent_workbench.fetch_model_names(f"http://localhost:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert names == ["gpt-6.1-terra", "gpt-6-luna"]

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and '<select id="model">' in source and "/api/models" in source
    code = r"""
const assert=require('node:assert/strict');
const {modelChoices}=AgentWorkbench;
const choice=modelChoices(["gpt-6.1-terra","gpt-6.1-terra","bad name","gpt-6-luna"], "gpt-6.1-terra[1m]");
assert.deepEqual(choice.options.map(item=>item.value), ["gpt-6.1-terra[1m]","gpt-6-luna"]);
assert.equal(choice.selected, "gpt-6.1-terra[1m]");
assert.equal(modelChoices(["qwen3.8-flash"], "").selected, "qwen3.8-flash");
assert.equal(modelChoices(["gpt-6-luna"], "not-listed").selected, "gpt-6-luna");
assert.deepEqual(modelChoices(null, "gpt-6.1-terra").options, []);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_014(tmp_path):
    import os
    import time

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and 'id="session"' in source
    code = r"""
const assert=require('node:assert/strict');
const {sessionWatch}=AgentWorkbench;
const root="a".repeat(32), other="b".repeat(32);
const runs=[
  {run_id:"old",session_id:root,state:"finished"},
  {run_id:"mine",session_id:root,state:"running"},
  {run_id:"theirs",session_id:other,state:"running"},
];
assert.equal(sessionWatch(runs, root, "theirs").run_id, "mine");
assert.equal(sessionWatch(runs, null, "theirs").run_id, "theirs");
assert.equal(sessionWatch(runs, null, null).run_id, "mine");
assert.equal(sessionWatch([{run_id:"done",session_id:root,state:"finished"}], root, null).run_id, "done");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
home = os.environ["STUB_DIR"]
if args[:2] == ["history", "list"]:
    print(json.dumps({{"kind": "result", "state": "succeeded", "sessions": []}}))
    raise SystemExit(0)
if "--session" in args:
    session = args[args.index("--session") + 1]
else:
    session = f"{{os.getpid():032x}}"
open(os.path.join(home, session), "w").write("\\n".join(args))
print(json.dumps({{"version": 1, "kind": "accepted", "session_id": session, "root_session_id": session, "turn_id": "turn", "project_id": "project"}}), flush=True)
print(json.dumps({{"version": 1, "kind": "accepted", "session_id": "{"c" * 32}", "root_session_id": session, "turn_id": "child", "project_id": "project"}}), flush=True)
time.sleep(30)
""")
    cli.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = agent_workbench.Manager(cli, workspace, tmp_path / "logs", environment={
        "PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir),
    })
    body = {"prompt": "并行", "model": "stub", "permission_mode": "read-only"}
    try:
        first = manager.start(body)
        second = manager.start(dict(body))
        assert first["run_id"] != second["run_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (
                len(manager.roots) == 2 and all(run.session_id for run in manager.runs.values())):
            time.sleep(0.05)
        assert len(manager.roots) == 2
        assert "c" * 32 not in manager.roots
        root = manager.require(first["run_id"]).session_id
        with pytest.raises(agent_workbench.RequestError) as busy:
            manager.start(body | {"session_id": root})
        assert busy.value.status == 409
        with pytest.raises(agent_workbench.RequestError) as unknown:
            manager.start(body | {"session_id": "b" * 32})
        assert unknown.value.status == 400
        third = manager.start(dict(body))
        assert third["run_id"] not in {first["run_id"], second["run_id"]}
        manager.require(first["run_id"]).stop()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and manager.require(first["run_id"]).state != "finished":
            time.sleep(0.05)
        assert manager.require(first["run_id"]).state == "finished"
        continued = manager.start(body | {"session_id": root})
        deadline = time.monotonic() + 5
        text = ""
        while time.monotonic() < deadline:
            text = (stub_dir / root).read_text(encoding="utf-8")
            if "--session" in text.splitlines():
                break
            time.sleep(0.05)
        assert "--session" in text.splitlines()
        manager.require(continued["run_id"]).stop()
    finally:
        manager.close()


def test_ac_aw_015(tmp_path):
    import os
    import time

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    assert 'id="effort"' in source and 'id="workspace"' in source
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
home = os.environ["STUB_DIR"]
session = args[args.index("--session") + 1] if "--session" in args else f"{{os.getpid():032x}}"
open(os.path.join(home, session), "w").write("\\n".join(args))
print(json.dumps({{"version": 1, "kind": "accepted", "session_id": session, "root_session_id": session, "turn_id": "turn", "project_id": "project"}}), flush=True)
time.sleep(30)
""")
    cli.chmod(0o755)
    launch = tmp_path / "launch"
    other = tmp_path / "other"
    missing = tmp_path / "missing"
    launch.mkdir()
    other.mkdir()
    manager = agent_workbench.Manager(cli, launch, tmp_path / "logs", environment={
        "PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir),
    })
    body = {"prompt": "档位", "model": "stub", "permission_mode": "read-only",
            "effort": "high", "workspace": str(other)}
    try:
        with pytest.raises(agent_workbench.RequestError):
            manager.start(body | {"effort": "max"})
        with pytest.raises(agent_workbench.RequestError):
            manager.start(body | {"workspace": str(missing), "effort": "low"})
        started = manager.start(body)
        deadline = time.monotonic() + 5
        root = None
        while time.monotonic() < deadline:
            root = manager.require(started["run_id"]).session_id
            if root and (stub_dir / root).exists():
                break
            time.sleep(0.05)
        argv = (stub_dir / root).read_text(encoding="utf-8").splitlines()
        assert argv[argv.index("--workspace") + 1] == str(other.resolve())
        assert argv[argv.index("--effort") + 1] == "high"
        assert manager.roots[root] == other.resolve()
        manager.require(started["run_id"]).stop()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and manager.require(started["run_id"]).state != "finished":
            time.sleep(0.05)
        with pytest.raises(agent_workbench.RequestError):
            manager.start(body | {"session_id": root, "workspace": str(launch)})
        continued = manager.start({"prompt": "续", "model": "stub", "permission_mode": "read-only",
                                    "session_id": root, "effort": "low"})
        deadline = time.monotonic() + 5
        text = ""
        while time.monotonic() < deadline:
            text = (stub_dir / root).read_text(encoding="utf-8")
            if "--session" in text.splitlines() and "low" in text.splitlines():
                break
            time.sleep(0.05)
        argv = text.splitlines()
        assert argv[argv.index("--workspace") + 1] == str(other.resolve())
        assert argv[argv.index("--effort") + 1] == "low"
        manager.require(continued["run_id"]).stop()
        sibling = tmp_path / "sibling"
        sibling.mkdir()
        relative = os.path.relpath(sibling, launch)
        moved = manager.start(body | {"workspace": relative, "prompt": "邻目录", "effort": "low"})
        deadline = time.monotonic() + 5
        moved_root = None
        while time.monotonic() < deadline:
            moved_root = manager.require(moved["run_id"]).session_id
            if moved_root and (stub_dir / moved_root).exists():
                break
            time.sleep(0.05)
        argv = (stub_dir / moved_root).read_text(encoding="utf-8").splitlines()
        assert argv[argv.index("--workspace") + 1] == str(sibling.resolve())
        manager.require(moved["run_id"]).stop()
    finally:
        manager.close()


def test_ac_aw_016(tmp_path):
    import os
    import time

    from dsh_lua.host.project_store import workspace_project_id

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and "/api/sessions" in source
    code = r"""
const assert=require('node:assert/strict');
const {sessionChoices, sessionMenuUpdate}=AgentWorkbench;
const root="a".repeat(32), live="d".repeat(32);
assert.deepEqual(sessionChoices(
  [{session_id:live},{session_id:"nope"}],
  [{session_id:root},{session_id:root}]
), [root, live]);
const signature=[root, live].join("\n");
assert.equal(sessionMenuUpdate(signature, root, [root, live], root, false).action, "keep");
assert.equal(sessionMenuUpdate(signature, root, [root, live], live, true).action, "defer");
assert.equal(sessionMenuUpdate("", "", [root], root, false).action, "rebuild");
assert.equal(sessionMenuUpdate(signature, root, [root, live], live, false).action, "value");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    launch = tmp_path / "launch"
    other = tmp_path / "other"
    launch.mkdir()
    other.mkdir()
    root = "a" * 32
    child = "c" * 32
    launch_project = workspace_project_id(str(launch.resolve()))
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
if args[:2] == ["history", "list"]:
    project = args[args.index("--project") + 1]
    sessions = []
    if project == {launch_project!r}:
        sessions = [
            {{"session_id": {root!r}, "root_session_id": {root!r}, "depth": 0}},
            {{"session_id": {child!r}, "root_session_id": {root!r}, "depth": 1}},
        ]
    print(json.dumps({{"kind": "result", "state": "succeeded", "sessions": sessions}}))
    raise SystemExit(0)
home = os.environ["STUB_DIR"]
open(os.path.join(home, "run"), "w").write("\\n".join(args))
print(json.dumps({{"version": 1, "kind": "accepted", "session_id": {root!r}, "root_session_id": {root!r}, "turn_id": "turn", "project_id": "project"}}), flush=True)
time.sleep(30)
""")
    cli.chmod(0o755)
    manager = agent_workbench.Manager(cli, launch, tmp_path / "logs", environment={
        "PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir),
    })
    body = {"prompt": "续库", "model": "stub", "permission_mode": "read-only"}
    try:
        listed = manager.library("")
        assert listed["sessions"] == [{"session_id": root, "workspace": str(launch.resolve()), "title": ""}]
        assert manager.library(str(other))["sessions"] == []
        with pytest.raises(agent_workbench.RequestError) as missing:
            manager.start(body | {"session_id": "b" * 32})
        assert missing.value.status == 400
        with pytest.raises(agent_workbench.RequestError) as nested:
            manager.start(body | {"session_id": child})
        assert nested.value.status == 400
        assert not (stub_dir / "run").exists()
        with pytest.raises(agent_workbench.RequestError):
            manager.start(body | {"session_id": root, "workspace": str(other)})
        started = manager.start(body | {"session_id": root})
        deadline = time.monotonic() + 5
        text = ""
        while time.monotonic() < deadline:
            path = stub_dir / "run"
            if path.exists():
                text = path.read_text(encoding="utf-8")
                if "--session" in text.splitlines():
                    break
            time.sleep(0.05)
        argv = text.splitlines()
        assert argv[argv.index("--session") + 1] == root
        assert argv[argv.index("--workspace") + 1] == str(launch.resolve())
        manager.require(started["run_id"]).stop()
    finally:
        manager.close()


def test_ac_aw_023(tmp_path):
    import asyncio
    import os

    from dsh_lua.host.project_store import ProjectStore, workspace_project_id

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and "catalog=1" in source
    code = r"""
const assert=require('node:assert/strict');
const {sessionOptionLabel}=AgentWorkbench;
const root="a".repeat(32), other="b".repeat(32);
const one=[{session_id:root,title:"甲",workspace:"/work/alpha"}];
assert.equal(sessionOptionLabel(root, one), "甲");
const two=one.concat([{session_id:other,title:"乙",workspace:"/work/beta"}]);
assert.equal(sessionOptionLabel(root, two), "甲 · alpha");
assert.equal(sessionOptionLabel(other, two), "乙 · beta");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    home = tmp_path / "home"
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()
    alpha_id = workspace_project_id(str(alpha.resolve()))
    beta_id = workspace_project_id(str(beta.resolve()))

    async def bind():
        for workspace in (alpha, beta):
            store = ProjectStore(home, workspace)
            await store.acquire()
            await store.close()

    asyncio.run(bind())
    root = "a" * 32
    other = "b" * 32
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
project = args[args.index("--project") + 1]
sessions = []
if project == {alpha_id!r}:
    sessions = [{{"session_id": {root!r}, "root_session_id": {root!r}, "depth": 0, "title": "甲"}}]
elif project == {beta_id!r}:
    sessions = [
        {{"session_id": {other!r}, "root_session_id": {other!r}, "depth": 0, "title": "乙"}},
        {{"session_id": {"c" * 32!r}, "root_session_id": {other!r}, "depth": 1, "title": "子"}},
    ]
print(json.dumps({{"kind": "result", "state": "succeeded", "sessions": sessions}}))
""")
    cli.chmod(0o755)
    manager = agent_workbench.Manager(cli, alpha, tmp_path / "logs", environment={
        "PATH": os.environ["PATH"], "DSH_LUA_HOME": str(home),
    })
    try:
        listed = sorted(manager.catalog()["sessions"], key=lambda item: item["workspace"])
        assert listed == [
            {"session_id": root, "workspace": str(alpha.resolve()), "title": "甲"},
            {"session_id": other, "workspace": str(beta.resolve()), "title": "乙"},
        ]
    finally:
        manager.close()


def test_ac_aw_024():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and 'id="live"' in source
    code = r"""
const assert=require('node:assert/strict');
const {liveFacts}=AgentWorkbench;
const rows=[
  {event:{kind:"activation_created",run_id:"run-1",name:"worker"}},
  {event:{kind:"tool_started",call_id:"call-1",name:"bash"}},
  {event:{kind:"tool_queued",call_id:"call-2",name:"read_file"}},
  {event:{kind:"approval_requested",request_id:"ask-1",operation:"bash"}},
  {event:{kind:"activation_finished",run_id:"run-2",name:"done"}},
];
assert.deepEqual(liveFacts(rows), ["子会话 worker", "工具 bash", "待审 bash"]);
rows.push({event:{kind:"tool_result",call_id:"call-1",name:"bash"}});
rows.push({event:{kind:"activation_finished",run_id:"run-1"}});
rows.push({event:{kind:"approval_resolved",request_id:"ask-1"}});
assert.deepEqual(liveFacts(rows), []);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_017():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and "cacheIdentity(snapshot && snapshot.output)" in source
    code = r"""
const assert=require('node:assert/strict');
const {cacheIdentity}=AgentWorkbench;
const key="a".repeat(64), prefix="b".repeat(64);
const shown=cacheIdentity({cache_identity:{cache_key_hash:key,prefix_hash:prefix,routing_state:false}});
assert.equal(shown.text, "键aaaaaaaa 前缀bbbbbbbb 路由无");
assert.equal(shown.title, key+" "+prefix);
assert.deepEqual(cacheIdentity({cache_identity:{prefix_hash:"short",routing_state:true}}), {text:"路由有", title:""});
assert.deepEqual(cacheIdentity({}), {text:"", title:""});
assert.equal(cacheIdentity({cache_identity:{prefix_hash:prefix,cache_key_hash:"计量问题"}}).text, "前缀bbbbbbbb");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_018(tmp_path):
    import os
    import time

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and 'id="replies"' in source
    code = r"""
const assert=require('node:assert/strict');
const {pendingReplies}=AgentWorkbench;
const asked={event:{kind:"approval_requested",request_id:"approval-1",operation:"read_file"}};
const answered={event:{kind:"approval_resolved",request_id:"approval-1",decision:"allow"}};
assert.equal(pendingReplies([asked]).length, 1);
assert.deepEqual(pendingReplies([asked, answered]), []);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
fd = int(args[args.index("--reply-fd") + 1])
home = os.environ["STUB_DIR"]
event = {{"kind": "approval_requested", "request_id": "approval-1", "operation": "read_file", "call_id": "call-1"}}
print(json.dumps({{"version": 1, "kind": "event", "event": event}}), flush=True)
open(os.path.join(home, "reply"), "wb").write(os.read(fd, 4096))
print(json.dumps({{"version": 1, "kind": "event", "event": {{"kind": "approval_resolved", "request_id": "approval-1", "decision": "allow"}}}}), flush=True)
print(json.dumps({{"version": 1, "kind": "result", "state": "succeeded"}}), flush=True)
""")
    cli.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = agent_workbench.Manager(cli, workspace, tmp_path / "logs", environment={
        "PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir),
    })
    try:
        started = manager.start({"prompt": "审批", "model": "stub", "permission_mode": "read-only"})
        run = manager.require(started["run_id"])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any((record["frame"].get("event") or {}).get("kind") == "approval_requested" for record in run.records):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("页面还没看到待审")
        assert run.reply({"request_id": "approval-1", "decision": "allow"})["run_id"] == run.id
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and run.state != "finished":
            time.sleep(0.05)
        assert (stub_dir / "reply").read_text(encoding="utf-8") == '{"request_id":"approval-1","decision":"allow"}\n'
        assert run.state == "finished"
        with pytest.raises(agent_workbench.RequestError) as finished:
            run.reply({"request_id": "approval-1", "decision": "deny"})
        assert finished.value.status == 409
    finally:
        manager.close()


def test_ac_aw_019(tmp_path):
    import os

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script
    code = r"""
const assert=require('node:assert/strict');
const {sessionLabel}=AgentWorkbench;
const root="a".repeat(32);
assert.equal(sessionLabel(root, [{session_id:root, title:"  读取文件  "}]), "读取文件");
assert.equal(sessionLabel(root, [{session_id:root, title:"  "}]), root.slice(0, 8));
assert.equal(sessionLabel(root, []), root.slice(0, 8));
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

    from dsh_lua.host.project_store import workspace_project_id
    launch = tmp_path / "launch"
    launch.mkdir()
    root = "b" * 32
    project = workspace_project_id(str(launch.resolve()))
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
if args[:2] == ["history", "list"]:
    project = args[args.index("--project") + 1]
    sessions = []
    if project == {project!r}:
        sessions = [{{"session_id": {root!r}, "root_session_id": {root!r}, "depth": 0, "title": "名单标题"}}]
    print(json.dumps({{"kind": "result", "state": "succeeded", "sessions": sessions}}))
    raise SystemExit(0)
raise SystemExit(1)
""")
    cli.chmod(0o755)
    manager = agent_workbench.Manager(cli, launch, tmp_path / "logs", environment={"PATH": os.environ["PATH"]})
    try:
        listed = manager.library("")
        assert listed["sessions"] == [{
            "session_id": root, "workspace": str(launch.resolve()), "title": "名单标题",
        }]
    finally:
        manager.close()


def test_ac_aw_020():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and 'id="skills-read"' in source
    code = r"""
const assert=require('node:assert/strict');
const {skillsRead}=AgentWorkbench;
const read={event:{kind:"tool_result",name:"read_skill",result:{state:"succeeded",value:{name:"demo"}}}};
const failed={event:{kind:"tool_result",name:"read_skill",result:{state:"failed",code:"file_not_available"}}};
const file={event:{kind:"tool_result",name:"read_file",result:{state:"succeeded",value:{name:"note.txt"}}}};
assert.deepEqual(skillsRead([file, failed, read, read]), ["demo"]);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_021():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script and "typeLabel" in source
    code = r"""
const assert=require('node:assert/strict');
const {Store,typeLabel}=AgentWorkbench;
const store=new Store();
const base={session_id:"root",root_session_id:"root",turn_id:"turn"};
store.ingest({...base,kind:"preview",channel:"thinking",stream_id:"turn:thinking",revision:1,text:"先看"});
store.ingest({...base,kind:"preview",channel:"thinking",stream_id:"turn:thinking",revision:2,text:"先看目录"});
store.ingest({...base,kind:"preview",channel:"answer",stream_id:"turn",revision:3,text:"正文"});
store.ingest({...base,kind:"assistant",seq:1,text:"正文"});
store.ingest({...base,kind:"terminal",seq:2,state:"succeeded"});
const rows=[...store.rows.values()].map((row)=>row.event);
assert.equal(typeLabel(rows.find((row)=>row.channel==="thinking")), "思考");
assert.equal(rows.find((row)=>row.channel==="thinking").text, "先看目录");
assert.equal(rows.find((row)=>row.kind==="assistant").text, "正文");
assert.equal(rows.filter((row)=>row.channel==="thinking").length, 1);
const failed=new Store();
failed.ingest({...base,kind:"preview",channel:"answer",stream_id:"turn",revision:1,text:"我先读文件"});
failed.ingest({...base,kind:"terminal",seq:3,state:"failed",code:"context_window_exceeded"});
assert.equal([...failed.rows.values()].find((row)=>row.event.channel==="answer").event.text, "我先读文件");
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_022():
    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script
    code = r"""
const assert=require('node:assert/strict');
const {Store,typeLabel}=AgentWorkbench;
const store=new Store();
const base={session_id:"root",root_session_id:"root",turn_id:"turn"};
store.ingest({...base,kind:"input",seq:1,text:"换一题"});
store.ingest({...base,kind:"model_input",seq:2,step:1,messages:[
  {role:"system",text:"规则"},
  {role:"user",text:"证明题"},
  {role:"user",text:"换一题"},
]});
store.ingest({...base,kind:"preview",channel:"answer",stream_id:"turn",revision:1,text:"361"});
store.ingest({...base,kind:"preview",channel:"thinking",stream_id:"turn:thinking",revision:2,text:"先想"});
const line=(row)=>typeLabel(row.event)+" "+(row.event.text||"");
const spoken=store.list().map(line).filter((item)=>/^(用户|思考|回复)/.test(item));
assert.deepEqual(spoken, ["用户 证明题","用户 换一题","思考 先想","回复预览 361"]);
assert.equal(store.list().some((row)=>(row.event.text||"").includes("规则")), false);
const compact=new Store();
compact.ingest({...base,kind:"model_input",seq:4,step:2,purpose:"conversation",messages:[
  {role:"system",text:"规则"},
  {role:"user",text:"第一句原话"},
  {role:"user",text:"仍留在尾部的原话"},
]});
compact.ingest({...base,kind:"compaction/start",seq:5,model_input_seq:4});
compact.ingest({...base,kind:"model_input",seq:6,step:2,purpose:"compaction",messages:[
  {role:"user",text:"把上面的当前会话收成一个摘要"},
]});
compact.ingest({...base,kind:"model_input",seq:7,step:3,purpose:"conversation",messages:[
  {role:"user",text:"以下为历史摘要\\n\\n<summary>\\n要点\\n</summary>"},
  {role:"user",text:"仍留在尾部的原话"},
]});
const after=compact.snapshots.get("root:7");
const kinds=compact.context(after).map((row)=>row.kind+" "+row.body);
assert.equal(kinds[0], "历史输入 第一句原话");
assert.equal(kinds.filter((item)=>item.startsWith("历史输入")).length, 1);
assert.equal(kinds.includes("用户 仍留在尾部的原话"), true);
assert.equal(compact.context(compact.snapshots.get("root:6")).some((row)=>row.kind==="历史输入"), false);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_ac_aw_025(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(agent_workbench, "MAX_LOG", 1000)
    monkeypatch.setattr(agent_workbench, "SEGMENT_RESERVE", 400)
    run = agent_workbench.Run.__new__(agent_workbench.Run)
    run.id = "ab" * 16
    run.records = []
    run._bytes = 0
    run._lock = threading.Lock()
    run._secrets = ()
    run.segment = 1
    run.path = tmp_path / f"{run.id}.jsonl"
    run.segments = [run.path]
    run._file = run.path.open("x", encoding="utf-8")
    try:
        for index in range(12):
            run.append("stdout", {"kind": "preview", "text": f"{index:02d}" + "测" * 40})
        assert len(run.segments) >= 2
        for path in run.segments:
            assert path.stat().st_size <= 1000
        closed = run.segments[0].read_text(encoding="utf-8")
        assert '"kind":"log_segment"' in closed and '"closed":true' in closed
        assert '"continued":true' in run.segments[1].read_text(encoding="utf-8")
        numbers = [
            record["frame"]["text"][:2]
            for record in run.records
            if record["frame"].get("kind") == "preview"
        ]
        assert numbers == [f"{index:02d}" for index in range(12)]
        joined = run.log_bytes().decode()
        assert joined.index('"text":"00') < joined.index('"text":"11')
        sealed = len(run.segments)
        with pytest.raises(agent_workbench.RequestError, match="单帧无法写入"):
            run.append("stdout", {"kind": "preview", "text": "超" * 1000})
        assert len(run.segments) == sealed
    finally:
        run._file.close()

    page = Path(__file__).resolve().parents[2] / "src/dsh_lua/channels/agent_workbench/index.html"
    source = page.read_text(encoding="utf-8")
    script = re.search(r'<script id="projection">(.*?)</script>', source, re.S)
    assert script
    code = r"""
const assert=require('node:assert/strict');
const {Store}=AgentWorkbench;
const store=new Store();
const base={session_id:"s",turn_id:"t"};
store.ingest({arrival_index:0,channel:"stdout",frame:{...base,kind:"preview",channel:"answer",stream_id:"a",revision:1,text:"前"}});
store.ingest({arrival_index:1,channel:"bridge",frame:{kind:"log_segment",segment:1,closed:true}});
store.ingest({arrival_index:2,channel:"bridge",frame:{kind:"log_segment",segment:2,continued:true}});
store.ingest({arrival_index:3,channel:"stdout",frame:{...base,kind:"preview",channel:"answer",stream_id:"b",revision:1,text:"后"}});
assert.equal(store.records.length, 4);
assert.deepEqual([...store.rows.values()].map((row)=>row.event.text), ["前","后"]);
"""
    result = subprocess.run(["node", "-e", script.group(1) + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def _stub_cli(tmp_path):
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    cli = tmp_path / "cli"
    cli.write_text(f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
home = os.environ["STUB_DIR"]
if args[:2] == ["history", "list"]:
    print(json.dumps({{"kind": "result", "state": "succeeded", "sessions": []}}))
    raise SystemExit(0)
session = args[args.index("--session") + 1] if "--session" in args else f"{{os.getpid():032x}}"
open(os.path.join(home, "argv"), "w").write("\\n".join(args))
print(json.dumps({{"version": 1, "kind": "accepted", "session_id": session, "root_session_id": session, "turn_id": "turn", "project_id": "project"}}), flush=True)
time.sleep(0.2)
""")
    cli.chmod(0o755)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return cli, workspace, stub_dir


def _await_argv(manager, stub_dir):
    started = manager.start({"prompt": "看参数", "model": "stub", "permission_mode": "workspace-write"})
    deadline = time.monotonic() + 5
    path = stub_dir / "argv"
    while time.monotonic() < deadline and not path.exists():
        time.sleep(0.05)
    assert path.exists()
    manager.require(started["run_id"]).stop()
    return path.read_text(encoding="utf-8").splitlines()


def test_ac_aw_026(tmp_path):
    extra = tmp_path / "extra"
    extra.mkdir()
    cli, workspace, stub_dir = _stub_cli(tmp_path)
    args = agent_workbench._parser().parse_args([
        "--cli", str(cli), "--workspace", str(workspace),
        "--extra-writable-dir", str(extra), "--extra-writable-dir", str(extra),
    ])
    assert args.extra_writable_dir == [extra, extra]
    manager = agent_workbench.Manager(
        cli, workspace, tmp_path / "logs",
        environment={"PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir)},
        extra_writable_dirs=args.extra_writable_dir,
    )
    try:
        argv = _await_argv(manager, stub_dir)
        assert argv.count("--extra-writable-dir") == 1
        assert str(extra.resolve()) in argv
    finally:
        manager.close()
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="额外可写目录"):
        agent_workbench.Manager(cli, workspace, tmp_path / "logs-missing", extra_writable_dirs=[missing])


def test_ac_aw_027(tmp_path):
    cli, workspace, stub_dir = _stub_cli(tmp_path)
    args = agent_workbench._parser().parse_args([
        "--cli", str(cli), "--workspace", str(workspace), "--disable-team-mode",
    ])
    assert args.disable_team_mode is True
    manager = agent_workbench.Manager(
        cli, workspace, tmp_path / "logs",
        environment={"PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir)},
        disable_team_mode=True,
    )
    try:
        argv = _await_argv(manager, stub_dir)
        assert "--disable-team-mode" in argv
    finally:
        manager.close()


def test_ac_aw_028(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import ssl
    import threading

    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", str(key),
        "-out", str(cert), "-days", "1", "-nodes", "-subj", "/CN=127.0.0.1",
        "-addext", "subjectAltName=IP:127.0.0.1",
    ], check=True, capture_output=True)
    args = agent_workbench._parser().parse_args(["--tls-trust", str(cert)])
    assert args.tls_trust == cert

    class Tags(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"models": [{"name": "gpt-6.1-terra"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Tags)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.delenv("DSH_TLS_TRUST", raising=False)
        with pytest.raises(agent_workbench.RequestError):
            agent_workbench.fetch_model_names(f"https://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("DSH_TLS_TRUST", str(cert))
        names = agent_workbench.fetch_model_names(f"https://127.0.0.1:{server.server_port}")
        assert names == ["gpt-6.1-terra"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    cli, workspace, stub_dir = _stub_cli(tmp_path)
    manager = agent_workbench.Manager(
        cli, workspace, tmp_path / "logs",
        environment={"PATH": os.environ["PATH"], "STUB_DIR": str(stub_dir)},
        tls_trust=cert,
    )
    try:
        argv = _await_argv(manager, stub_dir)
        assert argv[argv.index("--tls-trust") + 1] == str(cert)
    finally:
        manager.close()
