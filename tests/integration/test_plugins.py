"""验证对账入口；实时用例只接受显式提供的构建产物。"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tests/upstream/upstream_sync.py"
sys.path.insert(0, str(GATE.parent))
from upstream_live import BEHAVIOR, expected_events
from upstream_sync import evaluate

UPSTREAM_REVISION = "4b399c39a6d1479cd84ca591b4d7c88e24d38a96"
PACKAGES = {"added": "new", "modified": "changed", "removed": "old"}


def git(repository, *arguments, data=None):
    return subprocess.run(["git", "-C", str(repository), *arguments], input=data,
                          check=True, capture_output=True).stdout.decode().strip()


@pytest.fixture
def revisions(tmp_path):
    repository = tmp_path / "upstream.git"
    repository.mkdir()
    git(repository, "init", "--quiet", "--bare", "--object-format=sha1")
    data = bytearray()
    for number, names in enumerate((("changed", "old"), ("changed", "new")), 1):
        data.extend(f"commit refs/heads/sample\nmark :{number}\ncommitter Fixture <fixture@example.invalid> {number} +0000\ndata 1\n{number}\n".encode())
        if number == 2:
            data.extend(b"from :1\ndeleteall\n")
        for name in names:
            path = f"packages/example/{name}/package.json"
            payload = json.dumps({"name": f"@fixture/{name}", "version": str(number)}).encode()
            data.extend(f"M 100644 inline {path}\ndata {len(payload)}\n".encode() + payload + b"\n")
        data.extend(b"\n")
    git(repository, "fast-import", "--quiet", data=data)
    return repository, git(repository, "rev-parse", "sample^"), git(repository, "rev-parse", "sample")


def invoke(operation, revisions, tmp_path, manifest=None, *, entries=()):
    repository, base, candidate = revisions
    command = [sys.executable, "-B", str(GATE), operation, str(repository), base, candidate]
    if manifest is not None:
        path = tmp_path / "dispositions.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        command.append(str(path))
    result = subprocess.run([*command, *entries], cwd=ROOT, capture_output=True, text=True, timeout=150)
    assert result.returncode in (0, 1), result.stderr
    return result.returncode, json.loads(result.stdout)


def manifest(inventory):
    return {
        "version": 1, "base": inventory["base"], "candidate": inventory["candidate"],
        "dispositions": [{
            "id": change["id"], "paths": change["paths"], "behavior": BEHAVIOR,
            "committed": False, "state": "out_of_scope", "local": "无映射",
            "reason": "对账测试包", "impact": "不公开", "evidence": None,
        } for change in inventory["changes"]],
    }


def test_ac_pl_016(revisions, tmp_path):
    code, inventory = invoke("inventory", revisions, tmp_path)
    assert code == 0
    packages = {row["change"]: row["id"] for row in inventory["changes"] if row["id"].startswith("package:")}
    assert packages == {kind: f"package:@fixture/{name}" for kind, name in PACKAGES.items()}
    code, report = invoke("audit", revisions, tmp_path, manifest(inventory))
    assert code == 0 and report["audit"] == {"candidate": revisions[2], "missing": []}


def test_ac_pl_017(revisions, tmp_path):
    _, inventory = invoke("inventory", revisions, tmp_path)
    records = manifest(inventory)
    omitted = records["dispositions"].pop()
    code, report = invoke("audit", revisions, tmp_path, records)
    assert code == 1 and report["audit"]["candidate"] is None
    assert report["audit"]["missing"] == [{key: omitted[key] for key in ("id", "paths")}]


def test_ac_pl_018(revisions, tmp_path):
    _, inventory = invoke("inventory", revisions, tmp_path)
    records = manifest(inventory)
    good, bad = expected_events(), expected_events()
    bad[-1] = {"kind": "terminal", "state": "failed", "code": "fixture_failure"}
    traces = {side: {"version": 1, "input_sha256": "a" * 64, "events": events}
              for side, events in (("upstream", good), ("local", bad))}
    row = records["dispositions"][0]
    row.update(committed=True, state="verified", evidence=traces)
    code, report = invoke("release", revisions, tmp_path, records)
    assert code == 1 and report["release"]["behaviors"] == []
    assert {"code": "behavior_mismatch", "id": row["id"], "behavior": BEHAVIOR} in report["release"]["blockers"]


def test_ac_pl_019(revisions, tmp_path):
    _, inventory = invoke("inventory", revisions, tmp_path)
    records = manifest(inventory)
    row = records["dispositions"][0]
    row.update(committed=True, state="pending")
    code, report = invoke("release", revisions, tmp_path, records)
    assert code == 1 and report["release"]["behaviors"] == []
    assert {"code": "committed_behavior_unverified", "id": row["id"], "behavior": BEHAVIOR} in report["release"]["blockers"]


def test_ac_pl_020(tmp_path):
    options = dict(zip(("--upstream-build", "--node", "--local-cli"),
                       (os.getenv(name) for name in ("DSH_UPSTREAM_BUILD", "DSH_UPSTREAM_NODE", "DSH_LUA_EXECUTABLE"))))
    if not all(options.values()):
        pytest.skip("请提供上游隔离构建、Node 和本地安装版 CLI；不计为通过")
    repository = Path(os.environ.get("DSH_UPSTREAM_REPOSITORY", str(ROOT.parent / "deepseek-harness")))
    revisions = repository, UPSTREAM_REVISION, UPSTREAM_REVISION
    entries = [item for pair in options.items() for item in pair]
    records = {"version": 1, "base": UPSTREAM_REVISION, "candidate": UPSTREAM_REVISION, "dispositions": []}
    code, report = invoke("release", revisions, tmp_path, records, entries=entries)
    assert code == 0 and report["release"]["passed"]
    trace = report["live"]["upstream"]
    assert trace == report["live"]["local"] and trace["events"] == expected_events()


def test_live_text_proof_cannot_verify_another_behavior(revisions, tmp_path):
    _, inventory = invoke("inventory", revisions, tmp_path)
    records = manifest(inventory)
    trace = {"version": 1, "input_sha256": "a" * 64, "events": expected_events()}
    live = {"upstream": trace, "local": trace}
    row = records["dispositions"][0]
    row.update(committed=True, state="verified", evidence=live)
    assert evaluate(records, inventory, live)["release"]["behaviors"] == [{"id": row["id"], "behavior": BEHAVIOR}]
    row["behavior"] = "permission"
    assert not evaluate(records, inventory, live)["release"]["passed"]
