"""模型名单只在没有缓存时请求，refresh 才再请求。"""

import json

from dsh_lua.channels.tui import catalog


def test_missing_cache_requests_once_and_drops_auto(monkeypatch, tmp_path):
    calls = []

    def fetch(base):
        calls.append(base)
        return ["auto", "qwen"]

    monkeypatch.setattr(catalog, "fetch_model_names", fetch)
    environ = {"DSH_LUA_HOME": str(tmp_path), "DSH_BASE_URL": "http://127.0.0.1:9", "MODEL": "qwen"}
    first = catalog.ensure_catalog(None, environ)
    second = catalog.ensure_catalog(None, environ)
    assert first == second and calls == ["http://127.0.0.1:9"]
    names = [item["model"] for item in json.loads(first.read_text(encoding="utf-8"))["models"]]
    assert names == ["qwen[1m]"] and "auto" not in names
    catalog.ensure_catalog(None, environ, force=True)
    assert calls == ["http://127.0.0.1:9", "http://127.0.0.1:9"]
