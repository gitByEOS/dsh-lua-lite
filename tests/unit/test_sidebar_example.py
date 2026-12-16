"""最小宿主只负责挂载：投影进侧栏，静态文件不逃出目录。"""

import asyncio
import importlib.util

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST_FILE = ROOT / "examples" / "sidebar" / "host.py"


def load_host():
    spec = importlib.util.spec_from_file_location("sidebar_example_host", HOST_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_page_mounts_sidebar_and_channel_files_stay_inside():
    host = load_host()
    page, page_type = host.resolve_asset("/")
    script, script_type = host.resolve_asset("/host.js")
    sidebar, _ = host.resolve_asset("/sidebar/sidebar.js")
    assert page_type.startswith("text/html")
    html = page.read_text(encoding="utf-8")
    assert "id=\"sidebar\"" in html
    assert "id=\"passage\"" in html
    drill, drill_type = host.resolve_asset("/drill.js")
    assert drill_type.startswith("text/javascript")
    assert "loadDeck" in drill.read_text(encoding="utf-8")
    assert script_type.startswith("text/javascript")
    glue = script.read_text(encoding="utf-8")
    assert "Sidebar.mount" in glue
    for name in ("view.update", "onSay", "onDecide", "onAnswer", "onStop", "onNewSession", "onCapture"):
        assert name in glue
    assert sidebar.name == "sidebar.js"
    assert host.CHANNEL in sidebar.parents
    assert host.resolve_asset("/sidebar/../../pyproject.toml") is None
    deck = host.resolve_drill(ROOT / "examples" / "sidebar", "/drills.json")
    assert deck.name == "drills.json"
    assert host.resolve_drill(ROOT, "/drills.json") is None
    assert host._branch(ROOT / "examples" / "sidebar") == "master"
    assert host.Desk().permission == "workspace-write"


def test_live_frame_is_projected_and_drafts_collapse():
    host = load_host()
    desk = host.Desk()
    identity = {"session_id": "session", "turn_id": "t"}
    assert host.record(desk, {**identity, "seq": 1, "kind": "input", "text": "你好"})["kind"] == "user"
    preview = {**identity, "kind": "preview", "channel": "answer", "stream_id": "stream"}
    host.record(desk, {**preview, "revision": 1, "text": "你"})
    host.record(desk, {**preview, "revision": 2, "text": "你好"})
    assert [item["kind"] for item in desk.events] == ["user", "draft"]
    assert desk.events[-1]["text"] == "你好"


def test_application_frames_can_be_projected_without_host_ids(tmp_path):
    from dsh_lua import ApplicationSpec, RunInput, open_application

    async def model(request):
        yield "离线回答"

    async def run():
        host = load_host()
        desk = host.Desk()
        spec = ApplicationSpec(project_home=tmp_path / "home", workspace=tmp_path, model_transport=model)
        async with open_application(spec) as app:
            handle = await app.start_turn(RunInput("公开事件验证"))
            result = await handle.result()
            assert result["state"] == "succeeded", result
            page = await app.invoke("observe", {"session_id": handle.session_id, "after_event_id": 0})
            for item in page["events"]:
                host.record(desk, item)
        assert any(item["kind"] == "user" for item in desk.events)
        assert any(item["kind"] == "draft" and item["text"] == "离线回答" for item in desk.events)
        assert all(isinstance(item["id"], str) and item["turn_id"] for item in desk.events)

    asyncio.run(run())
