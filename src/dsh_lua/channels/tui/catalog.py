"""模型名单缓存。没有缓存才请求一次，refresh 才再请求。"""

import json
import os
from pathlib import Path
import re

from dsh_lua.channels.agent_workbench import RequestError, fetch_model_names
from dsh_lua.channels.tui.startup import load_choices


def catalog_file(environ=None):
    environ = os.environ if environ is None else environ
    home = Path(environ.get("DSH_LUA_HOME", "~/.dsh-lua")).expanduser()
    return home / "tui-models.json"


def _meta_file(path):
    return path.with_name("tui-models.meta.json")


def _stamp(environ, effort):
    return {
        "base_url": environ.get("DSH_BASE_URL", "").strip(),
        "effort": effort or "",
        "model": environ.get("MODEL") or "",
        "has_key": bool(environ.get("DSH_API_KEY")),
    }


def _declared(name, current):
    matched = re.fullmatch(r"(.+)(\[[0-9]{1,19}[kKmM]?])", current or "")
    if matched and matched.group(1) == name:
        return current
    if re.fullmatch(r".+\[[0-9]{1,19}[kKmM]?\]", name):
        return name
    return f"{name}[1m]"


def _identity(name, used):
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:120] or "model"
    candidate = text
    number = 2
    while candidate in used or len(candidate) > 128:
        suffix = f"-{number}"
        candidate = (text[:128 - len(suffix)] or "model") + suffix
        number += 1
    used.add(candidate)
    return candidate


def models_from_names(names, base, effort, environ):
    """名单里的 auto 不进候选，选择页用 refresh 占这个位置。"""
    current = environ.get("MODEL") or ""
    models, used = [], set()
    for name in names:
        plain = re.fullmatch(r"(.+)\[[0-9]{1,19}[kKmM]?\]", name)
        if (plain.group(1) if plain else name) == "auto":
            continue
        item = {
            "id": _identity(name, used),
            "label": name,
            "provider": "Responses",
            "base_url": base,
            "model": _declared(name, current),
        }
        if effort:
            item["effort"] = effort
        if environ.get("DSH_API_KEY"):
            item["api_key_env"] = "DSH_API_KEY"
        models.append(item)
    if not models:
        raise RequestError("模型列表为空", 502)
    return models


def _cache_ok(path, stamp):
    if not path.is_file() or _read_stamp(path) != stamp:
        return False
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(document, dict) and document.get("version") == 1 and document.get("models")


def _read_stamp(path):
    try:
        return json.loads(_meta_file(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path, models, stamp):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = json.dumps({"version": 1, "models": models}, ensure_ascii=False)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(document, encoding="utf-8")
    temporary.replace(path)
    meta = _meta_file(path)
    meta_tmp = meta.with_suffix(".json.tmp")
    meta_tmp.write_text(json.dumps(stamp, ensure_ascii=False), encoding="utf-8")
    meta_tmp.replace(meta)


def ensure_catalog(effort=None, environ=None, force=False):
    environ = os.environ if environ is None else environ
    path = catalog_file(environ)
    stamp = _stamp(environ, effort)
    if not force and _cache_ok(path, stamp):
        return path
    base = stamp["base_url"]
    names = fetch_model_names(base)
    _write(path, models_from_names(names, base, effort, environ), stamp)
    return path


def refresh_choices(environ=None):
    environ = os.environ if environ is None else environ
    stamp = _read_stamp(catalog_file(environ)) or {}
    path = ensure_catalog(stamp.get("effort") or None, environ, force=True)
    return load_choices(type("Args", (), {"models_file": str(path), "effort": None, "model": None})(), environ)
