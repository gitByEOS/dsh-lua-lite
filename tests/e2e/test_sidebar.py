"""真实浏览器加载侧栏导出资源，不依赖示例应用或外部模型。"""

from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import importlib.metadata
import json
import os
from pathlib import Path
import threading

import pytest
from playwright.sync_api import sync_playwright

from dsh_lua.channels import sidebar


ROOT = Path(__file__).resolve().parents[2]


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def browser_page(tmp_path):
    sidebar.render_sidebar_assets(tmp_path / "sidebar")
    (tmp_path / "index.html").write_text('''<!doctype html><html lang="zh-CN"><head>
<link rel="stylesheet" href="/sidebar/sidebar.css"></head><body>
<button id="outside">宿主按钮</button><div id="one" style="height:600px;width:420px"></div>
<div id="two" style="height:600px;width:420px"></div>
<script type="module">
import { Sidebar } from '/sidebar/sidebar.js';
window.Sidebar = Sidebar;
window.snapshot = (events = [], session_id = 'session', running = false) => ({session_id, running, events});
window.event = (id, kind, turn_id, fields = {}) => ({id, kind, turn_id, ...fields});
window.ready = true;
</script></body></html>''', encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(tmp_path)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as engine:
            executable = os.environ.get("DSH_BROWSER_EXECUTABLE")
            browser = engine.chromium.launch(executable_path=executable, headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.wait_for_function("window.ready === true")
            yield page
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_ac_sb_002(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.view = Sidebar.mount(document.querySelector('#one'));
          window.replayEvents = [event('u1','user','t1',{text:'第一轮'}), event('a1','draft','t1',{text:'回答一'}),
            event('u2','user','t2',{text:'第二轮'}), event('a2','draft','t2',{text:'回答二',revision:2})];
          view.update(snapshot(replayEvents)); view.update(snapshot(replayEvents));
        }''')
        assert page.locator("#one .turn").count() == 2
        assert page.locator("#one .turn-answer").all_text_contents() == ["回答一", "回答二"]
        assert page.locator("#one .user").first.evaluate("node => getComputedStyle(node).borderRadius") == '8px'
        assert page.locator("#one .editor").evaluate("node => getComputedStyle(node).borderRadius") == '8px'
        page.evaluate('''() => {
          view.update(snapshot([...replayEvents.slice(0,3), {...replayEvents[3],text:'修订三',revision:3}], 'session', true));
          view.update(snapshot([...replayEvents.slice(0,3), {...replayEvents[3],text:'过期二',revision:2}], 'session', true));
        }''')
        assert page.locator("#one .turn-answer").all_text_contents() == ["回答一", "修订三"]
        page.evaluate('''() => {
          const user = event('u','user','multi',{text:'同轮多步'});
          const preview = event('preview','draft','multi',{text:'中间稿',revision:1});
          const final = event('final','draft','multi',{text:'最终稿'});
          view.update(snapshot([user,preview,final], 'multi', true));
          view.update(snapshot([user,{...preview,text:'延迟草稿',revision:2},final], 'multi', true));
        }''')
        assert page.locator('#one .turn-answer').inner_text() == '最终稿'
        page.evaluate("view.update(snapshot([event('u1','user','t1',{text:'新会话'})], 'other'))")
        assert page.locator("#one .turn").count() == 1
        assert page.locator("#one .user").inner_text() == "新会话"
        error = page.evaluate('''() => {try {view.update(snapshot([{kind:'user', text:'坏数据'}]));} catch(e) {return e.message}}''')
        assert "身份" in error


def test_first_submission_receives_session_identity(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.view = Sidebar.mount(document.querySelector('#one'), {
            onCapture: async () => new Blob(['image'], {type:'image/png'}),
            onSay: async () => {
              view.update(snapshot([event('u','user','t',{text:'首条消息'})], 'created', true));
              return {ok:true};
            },
          }); view.update(snapshot([], null));
        }''')
        page.locator('#one button[title="截图"]').click()
        page.wait_for_function("document.querySelectorAll('#one .shots img').length === 1")
        page.locator('#one textarea').fill('首条消息')
        page.locator('#one .composer button').click()
        page.wait_for_function("document.querySelector('#one textarea').value === ''")
        assert page.locator('#one .user img').count() == 1
        assert page.locator('#one .shots img').count() == 0


def test_ac_sb_003(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.sent = []; window.answers = []; window.decisions = []; window.attempt = 0;
          window.revoked = []; const revoke = URL.revokeObjectURL.bind(URL);
          URL.revokeObjectURL = url => {revoked.push(url); revoke(url)};
          const actions = {
            onSay: async (text, images) => {sent.push({text, count: images.length, blob: images[0] instanceof Blob});
              if (++attempt === 1) throw Error('离线'); return {ok:true}},
            onCapture: async () => new Blob(['image'], {type:'image/png'}),
            onAnswer: async (id, value) => {answers.push(value); return {ok:answers.length > 1}},
            onDecide: async (id, value) => {decisions.push(value); return {ok:decisions.length > 1}},
          };
          window.first = Sidebar.mount(document.querySelector('#one'), actions);
          window.second = Sidebar.mount(document.querySelector('#two'), actions);
          const questions = [{id:'same',prompt:'选择',multiple:false,options:[{id:'yes',label:'确定'}]}];
          const events = [event('u','user','t',{text:'请操作'}),event('q','question','t',{request_id:'q',questions}),
            event('p','approval','t',{request_id:'p',operation:'写入 /workspace/file'})];
          first.update(snapshot(events)); second.update(snapshot(events));
        }''')
        page.locator('#one input[type="radio"]').check()
        page.locator('#two input[type="radio"]').check()
        assert page.locator('#one input[type="radio"]').is_checked()
        page.locator('#one button', has_text="回答").click()
        page.wait_for_function("answers.length === 1")
        assert page.locator('#one button', has_text="回答").is_enabled()
        page.locator('#one button', has_text="回答").click()
        page.wait_for_function("answers.length === 2")
        assert "选择" in page.locator('#one .card.settled').inner_text()
        assert "确定" in page.locator('#one .card.settled').inner_text()
        assert "写入 /workspace/file" in page.locator('#one').inner_text()
        page.get_by_role("button", name="允许", exact=True).first.click()
        page.wait_for_function("decisions.length === 1")
        page.get_by_role("button", name="允许", exact=True).first.click()
        page.wait_for_function("decisions.length === 2")
        page.locator('#one button[title="截图"]').click()
        page.wait_for_function("document.querySelectorAll('#one .shots img').length === 1")
        page.locator('#one textarea').fill("保留草稿")
        page.locator('#one .composer button').click()
        page.wait_for_function("attempt === 1")
        assert page.locator('#one textarea').input_value() == "保留草稿"
        assert page.locator('#one .shots img').count() == 1
        page.locator('#one .composer button').click()
        page.wait_for_function("attempt === 2 && document.querySelector('#one textarea').value === ''")
        assert page.evaluate("sent.every(item => item.blob && item.count === 1)")
        page.evaluate('''() => {
          first.unmount(); first.unmount();
          window.resolveCapture = null;
          window.third = Sidebar.mount(document.querySelector('#one'), {
            onSay: async () => ({ok:true}),
            onCapture: signal => new Promise(resolve => {window.resolveCapture = resolve; window.captureSignal=signal}),
          }); third.update(snapshot());
        }''')
        assert page.evaluate("revoked.length") == 1
        page.locator('#one button[title="截图"]').click()
        page.wait_for_function("resolveCapture !== null")
        page.evaluate('''() => {third.unmount(); resolveCapture(new Blob(['late'],{type:'image/png'}));}''')
        page.wait_for_timeout(50)
        assert page.locator('#one').inner_html() == ""
        assert page.evaluate("captureSignal.aborted")
        page.evaluate('''() => {
          window.resolveSend = null;
          window.fourth = Sidebar.mount(document.querySelector('#one'), {
            onSay: () => new Promise(resolve => {window.resolveSend=resolve}),
          }); fourth.update(snapshot());
        }''')
        page.locator('#one textarea').fill('在途消息')
        page.locator('#one .composer button').click()
        page.wait_for_function('resolveSend !== null')
        page.evaluate('fourth.unmount(); resolveSend({ok:true})')
        page.wait_for_timeout(50)
        assert page.locator('#one').inner_html() == ''


def test_ac_sb_004(tmp_path):
    assert "site-packages" in Path(sidebar.__file__).resolve().parts
    direct = importlib.metadata.distribution("dsh-lua").read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable")
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.fetch = () => {throw Error('组件不得联网')};
          const one = document.querySelector('#one');
          one.style.setProperty('--sidebar-background', 'rgb(255, 255, 255)');
          one.style.setProperty('--sidebar-color', 'rgb(20, 20, 20)');
          window.view = Sidebar.mount(one, {onSay: async () => ({ok:true})});
          view.update(snapshot([event('u','user','t',{text:'纯内存宿主'})]));
        }''')
        assert page.locator('#one .user').inner_text() == '纯内存宿主'
        assert not page.locator('#one button[title="截图"]').is_visible()
        assert page.locator('#one').evaluate("node => getComputedStyle(node).backgroundColor") == 'rgb(255, 255, 255)'
        assert page.locator('#one .card').count() == 0
        assert page.locator('#one textarea').evaluate('node => getComputedStyle(node).boxSizing') == 'border-box'
        assert page.locator('#outside').evaluate("node => getComputedStyle(node).color") == 'rgb(0, 0, 0)'
        page.evaluate('view.unmount()')
        assert page.locator('#one').get_attribute('class') == ''


def test_session_switch_isolates_pending_result(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.resolvePending = null;
          window.view = Sidebar.mount(document.querySelector('#one'), {
            onSay: () => new Promise(resolve => {window.resolvePending=resolve}),
          }); view.update(snapshot());
        }''')
        page.locator('#one textarea').fill('旧会话消息')
        page.locator('#one .composer button').click()
        page.wait_for_function('resolvePending !== null')
        page.evaluate("view.update(snapshot([], 'new-session'))")
        page.locator('#one textarea').fill('新会话草稿')
        page.evaluate('resolvePending({ok:true})')
        page.wait_for_timeout(50)
        assert page.locator('#one textarea').input_value() == '新会话草稿'


def test_example_capture_abort_removes_overlay(tmp_path):
    with browser_page(tmp_path) as page:
        (tmp_path / 'capture.js').write_bytes((ROOT / 'examples/sidebar/static/capture.js').read_bytes())
        page.evaluate('''async () => {
          const {captureRegion} = await import('/capture.js');
          window.captureController = new AbortController();
          window.captureResult = captureRegion(captureController.signal);
        }''')
        assert page.locator('.dsh-snip').count() == 1
        page.evaluate('captureController.abort()')
        assert page.evaluate('captureResult') is None
        assert page.locator('.dsh-snip').count() == 0


def test_example_host_stops_polling(tmp_path):
    with browser_page(tmp_path) as page:
        # 实际示例适配器同样通过独立静态站点加载
        for name in ('host.js', 'capture.js'):
            (tmp_path / name).write_bytes((ROOT / 'examples/sidebar/static' / name).read_bytes())
        page.evaluate('''async () => {
          const {mountHost} = await import('/host.js');
          window.requests = 0; window.activeRequests = 0; window.maximum = 0;
          window.host = mountHost(document.querySelector('#two'), {interval:10,request:async (path, options) => {
            requests++; activeRequests++; maximum=Math.max(maximum,activeRequests);
            await new Promise(resolve => setTimeout(resolve,30)); activeRequests--;
            return {ok:true,json:async () => snapshot()};
          }});
        }''')
        page.wait_for_function('requests >= 3')
        assert page.evaluate('maximum') == 1
        page.evaluate('host.unmount(); window.stoppedAt = requests')
        page.wait_for_timeout(100)
        assert page.evaluate('requests === stoppedAt')
        assert page.locator('#two').inner_html() == ''


def test_ac_sb_005(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.view = Sidebar.mount(document.querySelector('#one'), {
            onSay: async () => ({ok:true}),
            onAnswer: async () => ({ok:true}),
          });
          window.askEvents = [
            event('u','user','t',{text:'改等级'}),
            event('tool','tool','t',{call_id:'c1', name:'bash', display:'grep scratcher', phase:'tool_result'}),
            event('q','question','t',{request_id:'q', questions:[
              {id:'q1', prompt:'选哪档', multiple:false, options:[{id:'all', label:'两档都改'}]},
            ]}),
          ];
          view.update(snapshot(askEvents, 'session', true));
        }''')
        assert page.locator('#one .turn-process .card').count() == 1
        assert page.locator('#one .turn > .card').count() == 0
        page.locator('#one .turn-fold').click()
        assert page.locator('#one .card').is_visible()
        assert not page.locator('#one .process').is_visible()
        page.locator('#one .turn-fold').click()
        page.locator('#one input[type="radio"]').check()
        page.locator('#one button', has_text="回答").click()
        page.wait_for_function("document.querySelector('#one .card.settled')")
        assert page.locator('#one .card.settled').inner_text() == '选哪档\n两档都改'
        assert page.locator('#one .card input').count() == 0
        assert page.locator('#one .card button').count() == 0
        page.evaluate('''() => {
          view.update(snapshot([...askEvents, event('a','draft','t',{text:'改完了'})], 'session', false));
        }''')
        assert page.locator('#one .turn').evaluate("node => node.classList.contains('collapsed')")
        assert not page.locator('#one .card.settled').is_visible()
        page.locator('#one .turn-fold').click()
        assert page.locator('#one .card.settled').is_visible()
        assert page.locator('#one .card.settled').inner_text() == '选哪档\n两档都改'
        page.evaluate('''() => {
          view.unmount();
          window.view = Sidebar.mount(document.querySelector('#one'), {onSay: async () => ({ok:true})});
          view.update(snapshot([
            event('u','user','t',{text:'改等级'}),
            event('q','question','t',{request_id:'q', state:'answered', answers:{q1:'all'}, questions:[
              {id:'q1', prompt:'选哪档', multiple:false, options:[{id:'all', label:'两档都改'}]},
            ]}),
            event('a','draft','t',{text:'改完了'}),
          ]));
        }''')
        assert page.locator('#one .turn-fold').is_visible()
        assert page.locator('#one .turn').evaluate("node => node.classList.contains('collapsed')")
        assert not page.locator('#one .card.settled').is_visible()
        page.locator('#one .turn-fold').click()
        assert page.locator('#one .card.settled').inner_text() == '选哪档\n两档都改'
        assert page.locator('#one .card.settled').evaluate("node => getComputedStyle(node).borderRadius") == '8px'


def test_ac_sb_008(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.view = Sidebar.mount(document.querySelector('#one'), {onSay: async () => ({ok:true})});
          view.update(snapshot([
            event('u','user','t',{text:'读文件'}),
            event('r1','tool','t',{call_id:'c1', name:'read_file', display:'src/Scratcher.lua', phase:'tool_started'}),
            event('r2','tool','t',{call_id:'c2', name:'read_file', display:'src/User.lua:1-20', phase:'tool_result'}),
            event('r3','tool','t',{call_id:'c3', name:'read_file', display:'src/missing.lua', phase:'tool_result'}),
          ], 'session', true));
        }''')
        lines = page.locator('#one .turn-process .process').all_text_contents()
        assert lines == [
            '正在读取 Scratcher.lua',
            '已读取 User.lua:1-20',
            '已读取 missing.lua',
        ]


def test_ac_sb_010(tmp_path):
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.view = Sidebar.mount(document.querySelector('#one'), {onSay: async () => ({ok:true})});
          view.update(snapshot([
            event('u','user','t',{text:'检索'}),
            event('g1','tool','t',{call_id:'c1', name:'glob', display:'docs/designs 中 **/*.md', phase:'tool_started'}),
            event('g2','tool','t',{call_id:'c2', name:'grep', display:'src/Controllers/OinkyControl_v2.lua 中 Oinky', phase:'tool_result'}),
            event('g3','tool','t',{call_id:'c3', name:'glob', display:'**/*workbench*', phase:'tool_result'}),
          ], 'session', true));
        }''')
        lines = page.locator('#one .turn-process .process').all_text_contents()
        assert lines == [
            '正在检索 docs/designs 中 **/*.md',
            '已检索 src/Controllers/OinkyControl_v2.lua 中 Oinky',
            '已检索 **/*workbench*',
        ]


def test_ac_sb_007(tmp_path):
    png = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    with browser_page(tmp_path) as page:
        page.evaluate('''() => {
          window.sent = [];
          window.view = Sidebar.mount(document.querySelector('#one'), {
            onSay: async (text, images) => { sent.push({text, count: images.length, type: images[0] && images[0].type}); return {ok:true}; },
          });
          view.update(snapshot());
        }''')
        page.locator('#one textarea').click()
        page.evaluate('''(png) => {
          const input = document.querySelector('#one textarea');
          const binary = Uint8Array.from(atob(png), (ch) => ch.charCodeAt(0));
          const transfer = new DataTransfer();
          transfer.items.add(new File([binary], 'paste.png', {type: 'image/png'}));
          input.dispatchEvent(new ClipboardEvent('paste', {clipboardData: transfer, bubbles: true, cancelable: true}));
        }''', png)
        assert page.locator('#one .shots img').count() == 1
        page.locator('#one textarea').fill('看图')
        page.locator('#one button', has_text='发送').click()
        page.wait_for_function('window.sent.length === 1')
        assert page.evaluate('window.sent[0]') == {'text': '看图', 'count': 1, 'type': 'image/png'}
        prevented = page.evaluate('''() => {
          const input = document.querySelector('#one textarea');
          const transfer = new DataTransfer();
          transfer.setData('text/plain', '只贴文字');
          const event = new ClipboardEvent('paste', {clipboardData: transfer, bubbles: true, cancelable: true});
          input.dispatchEvent(event);
          return event.defaultPrevented;
        }''')
        assert prevented is False
        assert page.locator('#one .shots img').count() == 0
