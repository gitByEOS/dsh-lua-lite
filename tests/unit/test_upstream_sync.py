"""用隔离的 Git 对象和合成轨迹验证门禁，不验证产品入口。"""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "upstream" / "upstream_sync.py"
PACKAGE = "package:@fixture/changed"
PACKAGE_PATH = "packages/core/changed/src/turn.ts"
SECOND_PATH = "packages/core/changed/tests/turn.json"
EXPECTED = {
    PACKAGE: ("modified", [PACKAGE_PATH, SECOND_PATH]),
    "package:@fixture/new": ("added", ["packages/extra/new/package.json"]),
    "package:@fixture/old": ("removed", ["packages/extra/old/package.json"]),
    "package:@fixture/loader": ("modified", ["vendor/loader/src/resolve.ts"]),
    "composition:vendor/loader/src/resolve.ts": ("modified", ["vendor/loader/src/resolve.ts"]),
    "composition:apps/cli/config/backend.yml": ("added", ["apps/cli/config/backend.yml"]),
    "unclassified:future-layout/manifest.toml": ("added", ["future-layout/manifest.toml"]),
}


def git(repository, *arguments, data=None):
    return subprocess.run(
        ["git", "-C", str(repository), *arguments], input=data,
        check=True, capture_output=True,
    ).stdout


def trace():
    return {
        "version": 1,
        "input_sha256": "b" * 64,
        "events": [
            {"kind": "input", "text": "同一输入"},
            {"kind": "permission", "operation": "read", "decision": "deny"},
            {"kind": "failure", "operation": "read", "code": "denied", "message": "拒绝访问"},
            {"kind": "assistant", "text": "同一答复"},
            {"kind": "terminal", "state": "succeeded", "code": None},
        ],
    }


class UpstreamSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.directory = Path(temporary.name)
        cls.repository = cls.directory / "objects.git"
        cls.repository.mkdir()
        git(cls.repository, "init", "--quiet", "--bare", "--object-format=sha1")
        git(cls.repository, "fast-import", "--quiet", data=b"""commit refs/heads/fixture
mark :1
committer Fixture <fixture@example.invalid> 1 +0000
data 4
base
M 100644 inline packages/core/changed/package.json
data 27
{"name":"@fixture/changed"}
M 100644 inline packages/core/changed/src/turn.ts
data 3
old
M 100644 inline packages/extra/old/package.json
data 23
{"name":"@fixture/old"}
M 100644 inline vendor/loader/package.json
data 26
{"name":"@fixture/loader"}
M 100644 inline vendor/loader/src/resolve.ts
data 3
old

commit refs/heads/fixture
committer Fixture <fixture@example.invalid> 2 +0000
data 9
candidate
from :1
M 100644 inline packages/core/changed/src/turn.ts
data 3
new
M 100644 inline packages/core/changed/tests/turn.json
data 2
{}
D packages/extra/old/package.json
M 100644 inline packages/extra/new/package.json
data 23
{"name":"@fixture/new"}
M 100644 inline vendor/loader/src/resolve.ts
data 3
new
M 100644 inline apps/cli/config/backend.yml
data 22
plugin: !!js 'probe()'
M 100644 inline future-layout/manifest.toml
data 5
probe

""")
        cls.base = git(cls.repository, "rev-parse", "fixture^").decode().strip()
        cls.candidate = git(cls.repository, "rev-parse", "fixture").decode().strip()

    def run_gate(self, operation, manifest=None, *, base=None):
        arguments = [operation, str(self.repository), "--", self.base if base is None else base, self.candidate]
        if manifest is not None:
            path = self.directory / "dispositions.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            arguments.append(str(path))
        return subprocess.run([sys.executable, str(SCRIPT), *arguments], capture_output=True, text=True)

    def manifest(self):
        return {
            "version": 1, "base": self.base, "candidate": self.candidate,
            "dispositions": [{
                "id": identifier, "paths": [path], "behavior": "turn" if index == 0 else "fixture",
                "committed": False, "state": "out_of_scope", "local": "无映射",
                "reason": "不在首版承诺内", "impact": "本地不提供对应功能", "evidence": None,
            } for identifier, (_, paths) in EXPECTED.items() for index, path in enumerate(paths)],
        }

    def with_evidence(self):
        manifest = self.manifest()
        manifest["dispositions"][0].update(
            committed=True, state="verified", local="agent-loop",
            evidence={"upstream": trace(), "local": trace()},
        )
        return manifest

    def report(self, gate, manifest, code):
        result = self.run_gate(gate, manifest)
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout)

    def assert_blocked(self, report, code):
        self.assertIn(code, [blocker["code"] for blocker in report["release"]["blockers"]])
        self.assertFalse(report["release"]["passed"])
        self.assertEqual(report["release"]["behaviors"], [])

    def test_inventory_uses_both_commit_trees(self):
        result = self.run_gate("inventory")
        self.assertEqual(result.returncode, 0, result.stderr)
        inventory = json.loads(result.stdout)
        self.assertEqual((inventory["version"], inventory["base"], inventory["candidate"]),
                         (1, self.base, self.candidate))
        self.assertEqual(
            {row["id"]: (row["change"], row["paths"]) for row in inventory["changes"]}, EXPECTED,
        )
        self.assertEqual(result.stdout, self.run_gate("inventory").stdout)

    def test_only_full_local_commit_ids_are_accepted(self):
        blob = git(self.repository, "rev-parse", "fixture:vendor/loader/package.json").decode().strip()
        for revision in ("fixture", self.base[:12], blob, "f" * 40, "--help"):
            with self.subTest(revision=revision):
                self.assertEqual(self.run_gate("inventory", base=revision).returncode, 2)

    def test_missing_disposition_blocks_audit(self):
        manifest = self.manifest()
        omitted = manifest["dispositions"].pop()
        report = self.report("audit", manifest, 1)
        self.assertEqual(report["audit"]["missing"], [{"id": omitted["id"], "paths": omitted["paths"]}])
        self.assertIsNone(report["audit"]["candidate"])
        self.assert_blocked(report, "audit_incomplete")

    def test_one_behavior_does_not_cover_other_paths_in_the_same_package(self):
        manifest = self.manifest()
        manifest["dispositions"].pop(1)
        report = self.report("audit", manifest, 1)
        self.assertEqual(report["audit"]["missing"], [{"id": PACKAGE, "paths": [SECOND_PATH]}])
        self.assert_blocked(report, "audit_incomplete")

    def test_unclassified_paths_block_release_even_when_disposed(self):
        report = self.report("release", self.manifest(), 1)
        self.assertEqual(report["audit"]["candidate"], self.candidate)
        self.assert_blocked(report, "unclassified_change")

    def test_pending_and_intentional_difference_do_not_pass_release(self):
        for state in ("pending", "different", "out_of_scope"):
            with self.subTest(state=state):
                manifest = self.manifest()
                manifest["dispositions"][0].update(committed=True, state=state)
                audited = self.report("audit", manifest, 0)
                self.assertEqual(audited["audit"]["candidate"], self.candidate)
                self.assert_blocked(self.report("release", manifest, 1), "committed_behavior_unverified")

    def test_fixture_match_does_not_supply_public_entrypoint_evidence(self):
        report = self.report("release", self.with_evidence(), 1)
        self.assertEqual(report["audit"]["candidate"], self.candidate)
        self.assertEqual(report["internal_matches"], [{"id": PACKAGE, "behavior": "turn"}])
        self.assert_blocked(report, "public_entrypoint_evidence_missing")

    def test_trajectory_preserves_sequence_terminal_permissions_and_failures(self):
        for difference in ("order", "terminal", "permission", "failure", "fixture"):
            with self.subTest(difference=difference):
                manifest = self.with_evidence()
                local = manifest["dispositions"][0]["evidence"]["local"]
                events = local["events"]
                if difference == "order":
                    events[1], events[2] = events[2], events[1]
                elif difference == "terminal":
                    events[-1].update(state="failed", code="provider_failed")
                elif difference == "permission":
                    events[1]["decision"] = "allow"
                elif difference == "failure":
                    events[2]["code"] = "timeout"
                else:
                    local["input_sha256"] = "c" * 64
                report = self.report("release", manifest, 1)
                self.assertEqual(report["audit"]["candidate"], self.candidate)
                self.assertEqual(report["internal_matches"], [])
                self.assert_blocked(report, "behavior_mismatch")

    def test_empty_incomplete_or_unrecognized_evidence_is_invalid(self):
        for defect in ("absent", "empty", "missing_events", "missing_code", "wrong_version", "boolean_version",
                       "unknown_event", "early_terminal", "claimed_entrypoint", "invalid_terminal"):
            with self.subTest(defect=defect):
                manifest = self.with_evidence()
                disposition = manifest["dispositions"][0]
                local = disposition["evidence"]["local"]
                events = local["events"]
                match defect:
                    case "absent":
                        disposition["evidence"] = None
                    case "empty":
                        local["events"] = []
                    case "missing_events":
                        local.pop("events")
                    case "missing_code":
                        events[-1].pop("code")
                    case "wrong_version":
                        local["version"] = 2
                    case "boolean_version":
                        local["version"] = True
                    case "unknown_event":
                        events[1]["kind"] = "unexpected"
                    case "early_terminal":
                        events.insert(1, events[-1])
                    case "claimed_entrypoint":
                        local["entrypoint"] = "dsh --profile sdk-minimal"
                    case "invalid_terminal":
                        events[-1]["state"] = "failed"
                self.assertEqual(self.run_gate("release", manifest).returncode, 2)

    def test_wrong_input_versions_duplicate_and_unknown_dispositions_are_invalid(self):
        for defect in ("version", "candidate", "duplicate", "unknown", "unreadable_state", "no_dispositions"):
            with self.subTest(defect=defect):
                manifest = self.manifest()
                row = manifest["dispositions"][0]
                match defect:
                    case "version":
                        manifest["version"] = 2
                    case "candidate":
                        manifest["candidate"] = self.base
                    case "duplicate":
                        manifest["dispositions"].append(copy.deepcopy(row))
                    case "unknown":
                        row["id"] = "package:@fixture/unrelated"
                    case "unreadable_state":
                        row["state"] = []
                    case "no_dispositions":
                        manifest.pop("dispositions")
                self.assertEqual(self.run_gate("audit", manifest).returncode, 2)

    def test_dispositions_are_data_not_commands(self):
        marker = self.directory / "must-not-exist"
        manifest = self.manifest()
        manifest["dispositions"][0]["reason"] = f"$(touch {marker})"
        self.report("audit", manifest, 0)
        self.assertFalse(os.path.exists(marker))
