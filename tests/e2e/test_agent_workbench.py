"""安装版Agent工作台验收，浏览器测试不进入默认测试目录。"""

import asyncio
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from dsh_lua.channels import agent_workbench as bridge


ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = load("workbench_gateway", ROOT / "tests/integration/test_cli.py")


@pytest.fixture(autouse=True)
def installed_workbench():
    import importlib.metadata

    assert "site-packages" in Path(bridge.__file__).resolve().parts
    direct = importlib.metadata.distribution("dsh-lua").read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable")
    assert bridge.PAGE.is_file() and bridge.PAGE.parent == Path(bridge.__file__).parent
    executable = os.environ.get("DSH_LUA_EXECUTABLE")
    if executable:
        assert Path(executable).resolve() == Path(sys.executable).with_name("dsh-lua").resolve()


def projection(code):
    script = re.search(r'<script id="projection">(.*?)</script>', bridge.PAGE.read_text(), re.S)
    assert script, "网页缺少实际投影代码"
    result = subprocess.run(["node", "-e", script[1] + "\n" + code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_ac_aw_010(tmp_path):
    import select
    import signal

    executable = Path(sys.executable).with_name("dsh-lua-workbench")
    assert executable.is_file(), "必须运行已安装工作台命令"
    environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
    help_result = subprocess.run([str(executable), "--help"], cwd=tmp_path, env=environment,
                                 capture_output=True, text=True, timeout=10)
    assert help_result.returncode == 0 and "dsh-lua-workbench" in help_result.stdout
    assert "tests/e2e" not in help_result.stdout
    process = subprocess.Popen([str(executable)], cwd=tmp_path, env=environment,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([process.stdout], [], [], 10)[0], "工作台未公布地址"
        line = process.stdout.readline().strip()
        assert line.startswith("打开 http://127.0.0.1:"), line
        base = line.removeprefix("打开 ")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base, timeout=5) as response:
            assert response.read() == bridge.PAGE.read_bytes()
            assert response.headers["Server"].startswith("AgentWorkbench/1")
        with opener.open(base + "api/settings", timeout=5) as response:
            settings = json.load(response)
        assert Path(settings["cli"]) == Path(sys.executable).with_name("dsh-lua").resolve()
        assert Path(settings["workspace"]) == tmp_path.resolve()
        assert settings["runs"] == []
        assert (tmp_path / ".claude/agent-workbench").is_dir()
        assert not (tmp_path / ".claude/agent-workbench/home").exists(), "启动工作台不应创建业务会话"
        with pytest.raises(urllib.error.HTTPError) as missing:
            opener.open(base + "loop_debug.html", timeout=5)
        assert missing.value.code == 404
        process.send_signal(signal.SIGINT)
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (stdout, stderr)
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)


def test_ac_aw_001():
    projection("""
const assert=require('node:assert/strict'),s=new AgentWorkbench.Store();
const feed=(e)=>s.ingest({kind:'event',event:e});
feed({kind:'accepted',session_id:'root',root_session_id:'root',turn_id:'r',seq:1});
feed({kind:'tool_started',session_id:'root',turn_id:'r',call_id:'same',name:'bash',seq:2,time:200});
feed({kind:'subagent/catalog',session_id:'root',child_session_id:'child',parent_session_id:'root',name:'review',seq:3});
feed({kind:'tool_started',session_id:'child',turn_id:'c',call_id:'same',name:'read_file',seq:1,time:100});
feed({kind:'tool_result',session_id:'root',turn_id:'r',call_id:'same',name:'bash',seq:4,result:{state:'succeeded',value:{stdout:'done'}}});
const tools=s.list().filter(r=>r.id.startsWith('tool:'));
assert.equal(tools.length,2);assert.equal(tools[0].event.session_id,'root');
assert.equal(tools[0].events.length,2);assert.equal(s.state(tools[0]),'succeeded');
assert.equal(s.isChild(tools[1].event.session_id),true);assert.equal(s.source('child'),'review');
feed({kind:'preview',session_id:'root',turn_id:'r',stream_id:'s',revision:1,text:'part'});
feed({kind:'assistant',session_id:'root',turn_id:'r',seq:5,text:'final'});
assert.equal(s.list().filter(r=>['assistant','preview'].includes(r.event.kind)).length,1);
const replay=new AgentWorkbench.Store();replay.ingestLines(s.serialize());replay.ingestLines(s.serialize());
assert.deepEqual(replay.list().map(r=>r.id),s.list().map(r=>r.id));
""")


def test_ac_aw_002():
    projection("""
const assert=require('node:assert/strict'),s=new AgentWorkbench.Store();
const feed=(e)=>s.ingest({kind:'event',event:e});
feed({kind:'model_input',session_id:'root',turn_id:'r',seq:1,step:1,messages:[{role:'user',text:'first'}],tools:[]});
feed({kind:'model_input',session_id:'child',turn_id:'c',seq:1,step:1,messages:[{role:'user',text:'child-only'}],tools:[]});
feed({kind:'model_input',session_id:'root',turn_id:'r',seq:2,step:2,messages:[{role:'user',text:'first'},{role:'assistant',text:'check',tool_calls:[{id:'call',name:'bash',raw:'{"command":"pwd"}'}]},{role:'tool',tool_call_id:'call',result:{state:'succeeded',value:{stdout:'/work'}}}],tools:[{name:'bash'}]});
feed({kind:'model_output',session_id:'root',turn_id:'r',seq:3,source_event_seqs:[2],usage:{input_tokens:12,output_tokens:3}});
const snap=s.snapshots.get('root:2'),rows=s.context(snap);
assert.deepEqual(rows.map(r=>r.kind),['用户','回复','工具调用','工具结果']);
assert.deepEqual(rows.map(r=>r.index),[1,2,2,3]);assert.equal(JSON.parse(rows[2].body).command,'pwd');
assert.equal(s.context(s.snapshots.get('root:1')).length,1);assert.equal(s.snapshots.get('root:1').output,null);
assert.equal(s.context(s.snapshots.get('child:1'))[0].body,'child-only');assert.equal(snap.output.usage.input_tokens,12);
""")


def test_ac_aw_008():
    projection("""
const assert=require('node:assert/strict');
const usage=(input=1000,output=80,cache=750)=>({input_tokens:input,output_tokens:output,total_tokens:input+output,input_includes_cache:true,...cache===null?{}:{cache_read_input_tokens:cache}});
const format=AgentWorkbench.formatUsage;
assert.equal(format(usage()).text,'入1k 出80 缓750·75%');
assert.equal(format(usage()).title,'输入1,000 token；输出80 token；缓存命中750 token；输入token命中率75%');
assert.equal(format(usage(1000,80,null)).text,'入1k 出80 缓—');
assert.ok(format(usage(1000,80,null)).title.includes('缓存命中未返回'));
assert.equal(format(usage(1000,80,0)).text,'入1k 出80 缓0·0%');
assert.equal(format(usage(1000,80,1000)).text,'入1k 出80 缓1k·100%');
assert.equal(format(usage(0,0,0)).text,'入0 出0 缓0·—');
assert.equal(format(usage(10000,80,9999)).text,'入10k 出80 缓10k·99.9%');
assert.equal(format(usage(1250000,12300,500000)).text,'入1.3M 出12.3k 缓500k·40%');
assert.equal(format(usage(999,999,999)).text,'入999 出999 缓999·100%');
for(const invalid of [null,{},usage(true),usage(-1),usage(1000,80,1001),usage(1000,80,-1),usage(1000,80,true),usage(Number.MAX_SAFE_INTEGER+1),{...usage(),total_tokens:0}])assert.equal(format(invalid).text,'用量—');
assert.equal(format({...usage(),private_detail:'不能显示'}).text,format(usage()).text);
assert.ok(!format({...usage(),private_detail:'不能显示'}).title.includes('不能显示'));
const store=new AgentWorkbench.Store(),feed=e=>store.ingest({kind:'event',event:e});
feed({kind:'accepted',session_id:'root',root_session_id:'root',seq:1});
for(const [session,seq]of [['root',2],['child',1],['root',4]])feed({kind:'model_input',session_id:session,seq,messages:[]});
feed({kind:'model_output',session_id:'root',seq:3,source_event_seqs:[2],usage:usage()});
feed({kind:'model_output',session_id:'child',seq:2,source_event_seqs:[1],usage:usage(2000,10,0)});
feed({kind:'model_output',session_id:'root',seq:5,source_event_seqs:[4]});
const values=s=>[...s.snapshots.values()].map(snapshot=>format(snapshot.output?.usage));
assert.deepEqual(values(store).map(v=>v.text),['入1k 出80 缓750·75%','入2k 出10 缓0·0%','用量—']);
const replay=new AgentWorkbench.Store();replay.ingestLines(store.serialize());assert.deepEqual(values(replay),values(store));
""")


def cache_usage_reply():
    async def reply(payload, writer, reader):
        users = helpers_from_usage.content_text(payload)
        outputs = [item for item in payload['input'] if item.get('type') == 'function_call_output']
        if '缓存显示子核验' in users and '缓存显示根核验' not in users:
            packet = helpers_from_usage.completed('子缓存核验完成')
            usage = {'input_tokens': 2000, 'output_tokens': 50, 'total_tokens': 2050,
                     'input_tokens_details': {'cached_tokens': 500}}
        else:
            reads = [item for item in outputs if item['call_id'].startswith('cache-read-')]
            step = len(reads)
            if step == 0:
                packet = helpers_from_usage.completed('')
                packet['response']['output'] = [
                    {'type': 'function_call', 'name': 'subagent', 'call_id': 'cache-child',
                     'arguments': json.dumps({'name': 'cache_worker', 'description': '核对缓存展示',
                                              'prompt': '缓存显示子核验'}, ensure_ascii=False)},
                    {'type': 'function_call', 'name': 'read_file', 'call_id': 'cache-read-0',
                     'arguments': '{"name":"input.txt"}'},
                ]
            elif step < 5:
                packet = helpers_from_usage.tool_completed('cache-read-' + str(step), 'read_file', {'name': 'input.txt'})
            else:
                packet = helpers_from_usage.completed('缓存展示核验完成')
            usage = [
                {'input_tokens': 1000, 'output_tokens': 80, 'total_tokens': 1080, 'input_tokens_details': {'cached_tokens': 750}},
                {'input_tokens': 1000, 'output_tokens': 80, 'total_tokens': 1080, 'input_tokens_details': {'cached_tokens': 0}},
                {'input_tokens': 1000, 'output_tokens': 80, 'total_tokens': 1080, 'input_tokens_details': {'cached_tokens': 1000}},
                {'input_tokens': 1000, 'output_tokens': 80, 'total_tokens': 1080},
                {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0, 'input_tokens_details': {'cached_tokens': 0}},
                None,
            ][step]
        if usage is not None:
            packet['response']['usage'] = usage
        await helpers_from_usage.sse(writer, packet)
    return reply


helpers_from_usage = load('workbench_usage_gateway', ROOT / 'tests/integration/test_compaction.py')


def test_ac_aw_009(tmp_path):
    from playwright.sync_api import sync_playwright

    async def scenario():
        async with helpers_from_usage.gateway(cache_usage_reply()) as (endpoint, requests):
            with server(tmp_path, {'DSH_BASE_URL': endpoint.removesuffix('/v1/responses')}) as (base, manager):
                await asyncio.to_thread(browser_run, base)
                assert next(iter(manager.runs.values())).exit_code == 0
                assert len(requests) == 7

    def browser_run(base):
        browser_path = os.environ.get('AGENT_WORKBENCH_CHROMIUM')
        assert browser_path and Path(browser_path).is_file()
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=browser_path, headless=True)
            page = browser.new_page(viewport={'width': 1560, 'height': 980})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(base)
            browser_wait(page, '() => !document.getElementById("play").disabled')
            page.fill('#prompt', '缓存显示根核验')
            page.select_option('#model', 'cache-usage-loopback')
            page.click('#play')
            browser_wait(page, '() => window.agentWorkbenchUI.store.exit !== null', timeout=40)
            snapshots = page.evaluate('() => [...window.agentWorkbenchUI.store.snapshots.values()].map(s=>({id:s.id,root:s.event.session_id===window.agentWorkbenchUI.store.root,seq:s.event.seq}))')
            roots = sorted((item for item in snapshots if item['root']), key=lambda item: item['seq'])
            child = next(item for item in snapshots if not item['root'])
            expected = ['入1k 出80 缓750·75%', '入1k 出80 缓0·0% 丢失750', '入1k 出80 缓1k·100%',
                        '入1k 出80 缓—', '入0 出0 缓0·— 丢失1k', '用量—']
            assert len(roots) == len(expected)
            for snapshot, label in zip(roots, expected):
                page.select_option('#snapshot', snapshot['id'])
                browser_wait(page, f'() => document.getElementById("usage").textContent === {json.dumps(label)}')
                assert not page.locator('#context-follow').is_checked()
                assert page.locator('#usage').get_attribute('title') == page.locator('#usage').get_attribute('aria-label')
            page.select_option('#snapshot', child['id'])
            browser_wait(page, '() => document.getElementById("usage").textContent === "入2k 出50 缓500·25%"')
            page.select_option('#snapshot', roots[0]['id'])
            browser_wait(page, '() => document.getElementById("usage").textContent === "入1k 出80 缓750·75%"')
            assert page.locator('#usage').get_attribute('title') == '输入1,000 token；输出80 token；缓存命中750 token；输入token命中率75%'
            for width in (1560, 720, 390):
                page.set_viewport_size({'width': width, 'height': 900})
                if width <= 900:
                    page.click('#show-context')
                bounds = page.evaluate('''() => {
                    const usage=document.getElementById('usage').getBoundingClientRect();
                    const meta=document.getElementById('context-meta').getBoundingClientRect();
                    const tabs=[...document.querySelectorAll('[data-tab]')].map(n=>n.getBoundingClientRect());
                    return {usage:{x:usage.x,right:usage.right,height:usage.height},meta:{x:meta.x,right:meta.right,height:meta.height},tabs:tabs.map(r=>({x:r.x,right:r.right}))};
                }''')
                assert bounds['usage']['x'] >= bounds['meta']['x'] and bounds['usage']['right'] <= bounds['meta']['right']
                assert bounds['meta']['height'] <= 30 and bounds['usage']['height'] <= 18
                assert all(item['x'] >= 0 and item['right'] <= width for item in bounds['tabs'])
                page.screenshot(path=str(tmp_path / f'cache-usage-{width}.png'), full_page=True)
            page.click('[data-tab="team"]')
            assert page.locator('#usage').inner_text() == '只读'
            assert page.locator('#usage').get_attribute('title') == '团队任务只读视图'
            page.click('[data-tab="messages"]')
            log = page.evaluate('window.agentWorkbenchUI.store.serialize()')
            count = page.evaluate('window.agentWorkbenchUI.store.records.length')
            page.set_input_files('#file', {'name': 'cache-usage.jsonl', 'mimeType': 'application/x-ndjson', 'buffer': log.encode()})
            browser_wait(page, f'() => document.getElementById("run-label").textContent.includes("cache-usage.jsonl") && window.agentWorkbenchUI.store.records.length === {count}')
            page.select_option('#snapshot', roots[0]['id'])
            browser_wait(page, '() => document.getElementById("usage").textContent === "入1k 出80 缓750·75%"')
            assert not errors, errors
            browser.close()

    asyncio.run(asyncio.wait_for(scenario(), 80))


def test_ac_aw_006():
    projection("""
const assert=require('node:assert/strict'),s=new AgentWorkbench.Store();
const feed=e=>s.ingest(JSON.parse(JSON.stringify({kind:'event',event:e})));
feed({kind:'accepted',session_id:'root',root_session_id:'root',seq:1});
feed({kind:'team/mode',session_id:'root',teamId:'root',seq:2,event_id:2,enabled:true});
function task(id,status,revision,blockedBy=[],root='root',seq=revision+10){feed({kind:'team/task',session_id:root,teamId:root,seq,event_id:seq,time:1234,task:{id,subject:id,description:'说明',status,revision,blockedBy,writeScopes:[],ownerName:status==='in_progress'?'worker':undefined}})}
task('a','completed',1,[],'root',3);task('c','in_progress',1,[],'root',4);
task('d','pending',1,['a'],'root',5);task('e','pending',1,['c'],'root',6);
task('missing','pending',1,['absent'],'root',7);task('c','pending',0,[],'root',8);
task('a','pending',1,[],'other',1);
const before=s.serialize(),board=s.team('root');
assert.deepEqual(board.counts,{completed:1,claimed:1,ready:1,waiting:2,unfinished:4});
assert.equal(board.tasks.find(t=>t.task.id==='c').state,'claimed');
assert.equal(board.tasks.find(t=>t.task.id==='missing').blockers[0].status,'unknown');
assert.equal(s.team('other').tasks[0].state,'ready');assert.equal(s.serialize(),before);
task('d','deleted',2,['a'],'root',9);assert.equal(s.team('root').tasks.some(t=>t.task.id==='d'),false);
const replay=new AgentWorkbench.Store();replay.ingestLines(s.serialize());replay.ingestLines(s.serialize());
assert.deepEqual(replay.team('root'),s.team('root'));
assert.equal('heartbeat' in board,false);assert.equal('rerun' in board,false);
""")


@contextmanager
def server(tmp_path, environment=None):
    executable = os.environ.get("DSH_LUA_EXECUTABLE")
    assert executable and Path(executable).is_file(), "请显式指定非可编辑安装的DSH_LUA_EXECUTABLE"
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    (workspace / "input.txt").write_text("需要读取的正文", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key not in {
        "DSH_API_KEY", "DSH_BASE_URL", "MODEL", "EFFORT", "DSH_LUA_HOME", "PYTHONPATH"}}
    manager = bridge.Manager(executable, workspace, tmp_path / "logs", environment=env | dict(environment or {}))
    http = bridge.WorkbenchServer(manager)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{http.server_port}", manager
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)


def request(url, payload=None, headers=None):
    data = None if payload is None else json.dumps(payload).encode()
    default = {} if payload is None else {"Content-Type": "application/json", "X-Agent-Workbench": "1"}
    message = urllib.request.Request(url, data, default | dict(headers or {}))
    with urllib.request.urlopen(message, timeout=15) as response:
        return json.load(response)


async def wait_until(predicate, timeout=20):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.03)


def payload(prompt="开始检查"):
    return {"prompt": prompt, "model": "回环调试模型", "permission_mode": "workspace-write"}


def test_ac_aw_003(tmp_path):
    async def scenario():
        arrived = asyncio.Event()
        release = asyncio.Event()

        async def reply(writer):
            arrived.set()
            await release.wait()
            await helpers.send(writer, helpers.complete("完成检查"))

        async with helpers.endpoint(reply) as (url, captured):
            with server(tmp_path, {"DSH_BASE_URL": url.removesuffix('/v1/responses')}) as (base, manager):
                running = await asyncio.to_thread(request, base + "/api/run", payload())
                run = manager.require(running["run_id"])
                await arrived.wait()
                records = request(base + f"/api/runs/{run.id}/events")["records"]
                accepted = next(record["frame"] for record in records if record["frame"].get("kind") == "accepted")
                assert accepted["session_id"] == accepted["root_session_id"]
                with pytest.raises(urllib.error.HTTPError) as busy:
                    await asyncio.to_thread(request, base + "/api/run", payload() | {"session_id": accepted["session_id"]})
                assert busy.value.code == 409
                release.set()
                await wait_until(lambda: run.state == "finished")
                assert run.exit_code == 0
                assert run.records[-1]["frame"] == {"kind": "process_exit", "exit_code": 0, "is_forced": False}
                assert run.path.read_text().count('"arrival_index"') == len(run.records)
                replay = json.dumps(run.path.read_text())
                projection(f"const s=new AgentWorkbench.Store();s.ingestLines({replay});if(s.result.state!=='succeeded'||s.exit.exit_code!==0)throw Error('回放不一致');")
                arrived.clear()
                release.clear()
                second = await asyncio.to_thread(request, base + "/api/run", payload("停止检查"))
                stopping = manager.require(second["run_id"])
                await arrived.wait()
                await asyncio.to_thread(request, base + f"/api/runs/{stopping.id}/stop", {})
                await wait_until(lambda: stopping.state == "finished")
                assert stopping.exit_code == 130
                assert stopping.process.poll() is not None
                assert len(captured) == 2
    asyncio.run(asyncio.wait_for(scenario(), 45))


def test_ac_aw_004(tmp_path):
    with server(tmp_path, {"DSH_API_KEY": "test-secret-should-not-appear"}) as (base, manager):
        for headers in ({"Origin": "https://evil.invalid"}, {"X-Agent-Workbench": "0"}, {"Host": "evil.invalid"}):
            with pytest.raises(urllib.error.HTTPError) as error:
                request(base + "/api/run", payload(), headers)
            assert error.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as error:
            request(base + "/api/run", payload() | {"command": "unsafe"})
        assert error.value.code == 400
        with pytest.raises(urllib.error.HTTPError):
            request(base + "/../../.env")
        assert "test-secret" not in json.dumps(request(base + "/api/settings"))
        hidden = bridge.public_value({"_private": {"request": "x"}, "text": "test-secret-should-not-appear", "authorization": "Bearer x"}, manager.secrets)
        assert "test-secret" not in json.dumps(hidden)
        assert hidden["_private"] == "[已隐藏]"
    projection("""const s=new AgentWorkbench.Store();s.ingest({kind:'event',event:{kind:'input',session_id:'r',seq:1,text:'<img src=x onerror=alert(1)>'}});if(!s.list()[0].event.text.includes('<img'))throw Error('文本丢失');""")


def browser_wait(page, predicate, timeout=15):
    # 以普通函数求值等待，不为测试放宽网页禁止eval的策略。
    deadline = time.monotonic() + timeout
    while not page.evaluate(predicate):
        assert time.monotonic() < deadline, "浏览器未达到预期：" + page.locator("body").inner_text()
        page.wait_for_timeout(40)


def test_ac_aw_007(tmp_path):
    from playwright.sync_api import sync_playwright

    async def scenario():
        captured = []

        async def reply(writer):
            request_data = captured[-1]
            outputs = [item for item in request_data["input"] if item.get("type") == "function_call_output"]
            names = {item["name"] for item in request_data["tools"]}
            assert names >= {"team_task_create", "team_task_get", "team_task_list", "team_task_update"}
            if not outputs:
                name, arguments = "team_task_create", {"subject": "确认团队状态", "description": "只读展示验收"}
            else:
                latest = json.loads(outputs[-1]["output"])
                assert latest["state"] == "succeeded", latest
                task = latest["value"]
                if task["status"] == "completed":
                    await helpers.send(writer, helpers.complete("任务完成"))
                    return
                name, arguments = "team_task_update", {"task_id": task["id"], "expected_revision": task["revision"],
                                                       "action": "claim" if task["status"] == "pending" else "complete"}
            await helpers.send(writer, helpers.complete(output=[{"type": "function_call", "name": name,
                "call_id": "task-" + str(len(captured)), "arguments": json.dumps(arguments, ensure_ascii=False)}]))

        async with helpers.endpoint(reply) as (url, requests):
            captured = requests
            with server(tmp_path, {"DSH_BASE_URL": url.removesuffix('/v1/responses')}) as (base, manager):
                await asyncio.to_thread(browser_run, base)
                assert next(iter(manager.runs.values())).exit_code == 0
                assert len(captured) == 4

    def browser_run(base):
        browser_path = os.environ.get("AGENT_WORKBENCH_CHROMIUM")
        assert browser_path and Path(browser_path).is_file()
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=browser_path, headless=True)
            page = browser.new_page(viewport={"width": 1500, "height": 900})
            page.goto(base)
            browser_wait(page, "() => !document.getElementById('play').disabled")
            page.evaluate("window.agentWorkbenchUI.load([{kind:'event',event:{kind:'accepted',session_id:'offline',seq:1}},{kind:'event',event:{kind:'team/task',session_id:'offline',teamId:'offline',seq:2,task:{id:'task-1',revision:1,status:'pending',subject:'无模型输入',blockedBy:[],writeScopes:[]}}}])")
            page.click('[data-tab="team"]')
            assert "无模型输入" in page.locator("#context").inner_text()
            assert "可认领" in page.locator("#context").inner_text()
            page.fill("#prompt", "创建认领并完成一条团队任务")
            page.select_option("#model", "回环团队模型")
            page.click("#play")
            browser_wait(page, "() => window.agentWorkbenchUI.store.exit!==null", timeout=30)
            browser_wait(page, "() => document.getElementById('context').textContent.includes('确认团队状态')")
            assert "已完成 1" in page.locator("#context").inner_text()
            assert "未完成 0" in page.locator("#context").inner_text()
            assert "不推断启动、失败或心跳" in page.locator("#context-meta").inner_text()
            page.locator('[data-task-id="task-1"] .team-row').click()
            page.locator(".team-entry .detail").wait_for(state="visible")
            count = page.evaluate("window.agentWorkbenchUI.store.records.length")
            log = page.evaluate("window.agentWorkbenchUI.store.serialize()")
            page.set_input_files("#file", {"name": "team-replay.jsonl", "mimeType": "application/x-ndjson", "buffer": log.encode()})
            browser_wait(page, f"() => document.getElementById('run-label').textContent==='回放 team-replay.jsonl' && window.agentWorkbenchUI.store.records.length==={count}")
            assert "已完成 1" in page.locator("#context").inner_text()
            page.screenshot(path=str(tmp_path / "team-status.png"), full_page=True)
            browser.close()

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_ac_aw_005(tmp_path):
    # 此节点使用真实浏览器，不以DOM字符串或假CLI代替完整链路。
    from playwright.sync_api import sync_playwright

    async def scenario(browser_path):
        captured = []
        child_prompt = "核对调试子任务"

        def call(name, identifier, arguments):
            return {"type": "function_call", "name": name, "call_id": identifier,
                    "arguments": json.dumps(arguments, ensure_ascii=False)}

        async def reply(writer):
            request_data = captured[-1]
            users = [item.get("content", "") for item in request_data["input"] if item.get("role") == "user"]
            is_child = any(child_prompt in str(value) for value in users)
            outputs = [item for item in request_data["input"] if item.get("type") == "function_call_output"]
            if is_child:
                output = "子代理已复核" if outputs else None
                await helpers.send(writer, helpers.complete(output, None if output else [call("read_file", "child-read", {"name": "input.txt"})]))
            elif not outputs:
                await helpers.send(writer, helpers.complete(output=[
                    call("bash", "root-bash", {"command": "printf 'debug-command-ok'"}),
                    call("read_file", "root-read", {"name": "input.txt"}),
                    call("create_file", "root-write", {"name": "output.txt", "text": "调试页写入成功"}),
                    call("subagent", "root-child", {"name": "review", "description": "检查文件", "prompt": child_prompt}),
                ]))
            else:
                await helpers.send(writer, helpers.complete("主会话检查完成"))

        async with helpers.endpoint(reply) as (url, requests):
            captured = requests
            with server(tmp_path, {"DSH_BASE_URL": url.removesuffix('/v1/responses')}) as (base, manager):
                result = await asyncio.to_thread(browser_run, base, tmp_path, browser_path)
                assert result["xss"] is False
                run = next(iter(manager.runs.values()))
                assert run.exit_code == 0, run.path.read_text()
                assert (manager.workspace / "output.txt").read_text() == "调试页写入成功"
                kinds = [record["frame"].get("event", record["frame"]).get("kind") for record in run.records]
                assert "subagent/catalog" in kinds and "model_input" in kinds
                assert len(captured) >= 4

    def browser_run(base, directory, browser_path):
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=browser_path, headless=True)
            page = browser.new_page(viewport={"width": 1560, "height": 980})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base)
            browser_wait(page, "() => !document.getElementById('play').disabled")
            page.fill("#prompt", "真实工具与子代理调试")
            page.select_option("#model", "回环调试模型")
            page.select_option("#permission", "workspace-write")
            page.click("#play")
            browser_wait(page, "() => window.agentWorkbenchUI.store.exit!==null", timeout=40)
            page.wait_for_timeout(150)
            assert page.locator(".source.child").count() > 0
            assert all(page.locator("#timeline").inner_text().find(name) >= 0 for name in ("bash", "read_file", "create_file"))
            selection = page.evaluate("""()=>{const ui=window.agentWorkbenchUI;const snapshot=[...ui.store.snapshots.values()].find(s=>s.event.session_id===ui.store.root&&(s.event.messages||[]).some(m=>(m.tool_calls||[]).length));const row=ui.store.list().find(r=>r.event.kind==='model_input'&&r.event.seq===snapshot.event.seq&&r.event.session_id===snapshot.event.session_id);return {row:row.id,snapshot:snapshot.id}}""")
            page.locator(f'[data-row-id="{selection["row"]}"] .row').click()
            browser_wait(page, "() => document.querySelectorAll('.context-row').length>0")
            assert not page.locator("#context-follow").is_checked()
            page.evaluate("window.agentWorkbenchUI.render()")
            assert page.locator("#snapshot").input_value() == selection["snapshot"]
            assert "工具调用" in page.locator("#context").inner_text()
            assert "工具结果" in page.locator("#context").inner_text()
            first_call = page.locator(".context-entry").filter(has_text="工具调用").first
            first_call.locator(".context-row").click()
            first_call.locator(".detail").wait_for(state="visible")
            assert "debug-command-ok" in first_call.locator(".detail").inner_text()
            page.click('[data-tab="tools"]')
            assert page.locator("#context details").count() > 0
            page.click('[data-tab="messages"]')
            child_snapshot = page.evaluate("() => [...window.agentWorkbenchUI.store.snapshots.values()].find(s=>s.event.session_id!==window.agentWorkbenchUI.store.root).id")
            page.select_option("#snapshot", child_snapshot)
            child_session = child_snapshot.rsplit(":", 1)[0]
            browser_wait(page, f"() => document.getElementById('context-identity').textContent.startsWith({json.dumps(child_session)})")
            assert "核对调试子任务" in page.locator("#context").inner_text()
            assert "真实工具与子代理调试" not in page.locator("#context").inner_text()
            page.select_option("#snapshot", selection["snapshot"])
            page.fill("#search", "read_file")
            browser_wait(page, "() => document.querySelectorAll('#timeline .entry').length>0")
            assert "read_file" in page.locator("#timeline").inner_text()
            page.fill("#search", "")
            log = page.evaluate("window.agentWorkbenchUI.store.serialize()")
            count = page.evaluate("window.agentWorkbenchUI.store.records.length")
            page.set_input_files("#file", {"name": "replay.jsonl", "mimeType": "application/x-ndjson", "buffer": log.encode()})
            browser_wait(page, f"() => document.getElementById('run-label').textContent==='回放 replay.jsonl' && window.agentWorkbenchUI.store.records.length==={count}")
            page.evaluate("""()=>{const ui=window.agentWorkbenchUI;const snapshot=[...ui.store.snapshots.values()].find(s=>s.event.session_id===ui.store.root&&(s.event.messages||[]).some(m=>(m.tool_calls||[]).length));ui.choose(ui.store.list().find(r=>r.event.kind==='model_input'&&r.event.seq===snapshot.event.seq&&r.event.session_id===snapshot.event.session_id))}""")
            browser_wait(page, "() => document.getElementById('context-follow').checked===false")
            page.locator(".context-entry").filter(has_text="工具调用").first.locator(".context-row").click()
            page.locator(".context-entry.open .detail").first.wait_for(state="visible")
            page.screenshot(path=str(directory / "agent-workbench.png"), full_page=True)
            page.set_viewport_size({"width": 720, "height": 900})
            page.click("#show-context")
            assert page.locator("#context-pane").is_visible()
            assert not page.locator("#timeline-pane").is_visible()
            page.screenshot(path=str(directory / "agent-workbench-mobile.png"), full_page=True)
            page.click("#show-timeline")
            page.evaluate("window.__injected=false;window.agentWorkbenchUI.load([{kind:'event',event:{kind:'input',session_id:'x',seq:1,text:'<img src=x onerror=window.__injected=true>'}}])")
            assert page.locator("#timeline img").count() == 0
            assert not errors, errors
            result = {"xss": page.evaluate("window.__injected")}
            browser.close()
            return result

    browser_path = os.environ.get("AGENT_WORKBENCH_CHROMIUM")
    assert browser_path and Path(browser_path).is_file(), "请指定AGENT_WORKBENCH_CHROMIUM"
    asyncio.run(asyncio.wait_for(scenario(browser_path), 70))
