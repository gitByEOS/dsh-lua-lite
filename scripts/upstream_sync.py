"""只读核对上游 Git 对象，必要时运行两个发布入口采集轨迹。"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

if __package__:
    from .upstream_live import BEHAVIOR, capture, expected_events
else:
    from upstream_live import BEHAVIOR, capture, expected_events


PACKAGE_MANIFEST = re.compile(
    r"(?:packages/[^/]+/[^/]+|vendor/[^/]+|apps/[^/]+|native/system(?:/packages/[^/]+)?"
    r"|benchmarks|website|python/sdk-runtime)/package\.json"
)
PACKAGE_NAME = re.compile(r"(?:@[a-zA-Z0-9_.-]+/)?[a-zA-Z0-9_.-]+")
COMPOSITION = re.compile(
    r"(?:vendor/(?:loader|group|include|hmr)|packages/(?:bundle|boot)|apps/cli/(?:config|src))/"
    r"|(?:package\.json|pnpm-workspace\.yaml|pnpm-lock\.yaml)$"
)
STATES = ("pending", "verified", "different", "out_of_scope")
EVENT_FIELDS = {
    "input": ("text",),
    "assistant": ("text",),
    "permission": ("operation", "decision"),
    "failure": ("operation", "code", "message"),
    "terminal": ("state", "code"),
}


def git(repository, *arguments):
    # 禁止缺对象时触发 promisor 远程拉取；只允许调用方选定的本地仓库。
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(
        ["git", "--no-pager", "--no-replace-objects", "--no-lazy-fetch", "-C", str(repository), *arguments],
        env=environment, capture_output=True, stdin=subprocess.DEVNULL,
    )
    if result.returncode:
        raise ValueError(f"无法读取本地 Git 对象（{arguments[0]}）：{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def parse_json(raw):
    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 对象字段重复")
        return result

    def invalid_number(value):
        raise ValueError(f"无效 JSON 数值：{value}")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=invalid_number)


def commit_tree(repository, commit, width):
    if not re.fullmatch(rf"[0-9a-f]{{{width}}}", commit):
        raise ValueError("基线和候选都必须是完整的本地提交 ID")
    if git(repository, "rev-parse", f"--disambiguate={commit}").splitlines() != [commit.encode("ascii")]:
        raise ValueError(f"本地不存在对象 {commit}")
    if git(repository, "cat-file", "-t", commit) != b"commit\n":
        raise ValueError(f"对象不是提交：{commit}")
    tree = {}
    for record in git(repository, "ls-tree", "-rz", "--full-tree", commit).split(b"\0")[:-1]:
        entry, path = record.split(b"\t", 1)
        name = path.decode("utf-8")
        if name in tree:
            raise ValueError(f"Git 树路径重复：{name!r}")
        tree[name] = entry.decode("ascii").split()
    return tree


def package_roots(repository, tree):
    packages = {}
    names = set()
    for path, (mode, kind, oid) in tree.items():
        if not PACKAGE_MANIFEST.fullmatch(path):
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError(f"包清单不是普通文件：{path!r}")
        manifest = parse_json(git(repository, "cat-file", "blob", oid))
        name = manifest.get("name") if isinstance(manifest, dict) else None
        if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name) or name in names:
            raise ValueError(f"包名缺失、无效或重复：{path!r} 的 {name!r}")
        names.add(name)
        packages[PurePosixPath(path).parent] = name
    return packages


def owner(path, packages):
    return next((packages[parent] for parent in path.parents if parent in packages), None)


def change_kind(is_before, is_after):
    if not is_before:
        return "added"
    return "modified" if is_after else "removed"


def is_composition(path):
    return COMPOSITION.match(path.as_posix()) or (
        path.suffix in (".yml", ".yaml") and
        any(token in path.parts or token in path.name for token in ("cordis", "profile", "overlay", "bundle"))
    )


def inventory(repository, base, candidate):
    if git(repository, "rev-parse", "--show-prefix") != b"\n":
        raise ValueError("请指定上游仓库根目录或裸仓库")
    object_format = git(repository, "rev-parse", "--show-object-format").strip()
    width = {b"sha1": 40, b"sha256": 64}.get(object_format)
    if width is None:
        raise ValueError("不支持此 Git 对象格式")
    before, after = (commit_tree(repository, commit, width) for commit in (base, candidate))
    old_packages, new_packages = (package_roots(repository, tree) for tree in (before, after))
    package_paths = defaultdict(set)
    changes = []
    for filename in sorted(before.keys() | after.keys()):
        path = PurePosixPath(filename)
        old_owner = owner(path, old_packages) if filename in before else None
        new_owner = owner(path, new_packages) if filename in after else None
        is_content_changed = before.get(filename) != after.get(filename)
        if not is_content_changed and old_owner == new_owner:
            continue
        for name in {old_owner, new_owner} - {None}:
            package_paths[name].add(filename)
        kind = change_kind(filename in before, filename in after)
        is_known_composition = is_composition(path)
        if is_content_changed and is_known_composition:
            changes.append(change(f"composition:{filename}", kind, [filename]))
        is_unowned = (filename in before and old_owner is None) or (filename in after and new_owner is None)
        is_unknown_manifest = path.name == "package.json" and filename != "package.json" and not PACKAGE_MANIFEST.fullmatch(filename)
        is_submodule = any(tree[filename][1] == "commit" for tree in (before, after) if filename in tree)
        if (is_unowned and not is_known_composition) or is_unknown_manifest or is_submodule:
            changes.append(change(f"unclassified:{filename}", kind, [filename]))
    old_names, new_names = set(old_packages.values()), set(new_packages.values())
    for name, paths in package_paths.items():
        changes.append(change(f"package:{name}", change_kind(name in old_names, name in new_names), sorted(paths)))
    return {"version": 1, "base": base, "candidate": candidate, "changes": sorted(changes, key=lambda row: row["id"])}


def change(identifier, kind, paths):
    return {"id": identifier, "change": kind, "paths": paths}


def exact_fields(value, fields, label):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"{label} 字段不符合约定，应为 {'、'.join(fields)}")


def version_one(value, label):
    if type(value) is not int or value != 1:
        raise ValueError(f"{label}版本必须为整数 1")


def is_text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\ud800-\udfff]", value)


def validate_event(event, label):
    kind = event.get("kind") if isinstance(event, dict) else None
    if not isinstance(kind, str) or kind not in EVENT_FIELDS:
        raise ValueError(f"{label}的事件类型不受支持")
    fields = EVENT_FIELDS[kind]
    exact_fields(event, ("kind", *fields), label)
    if kind == "terminal":
        state, code = event["state"], event["code"]
        is_valid = code is None if state == "succeeded" else state in ("failed", "cancelled") and is_text(code)
    else:
        is_valid = all(is_text(event[field]) for field in fields)
        if kind == "permission":
            is_valid = is_valid and event["decision"] in ("allow", "deny", "requires_approval")
    if not is_valid:
        raise ValueError(f"{label}含无效事件值")
    return kind


def validate_trace(trace, label):
    exact_fields(trace, ("version", "input_sha256", "events"), label)
    version_one(trace["version"], label)
    digest = trace["input_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"{label}缺少有效的输入夹具摘要")
    events = trace["events"]
    if not isinstance(events, list) or not events:
        raise ValueError(f"{label}没有事件")
    kinds = [validate_event(event, f"{label}事件 {index}") for index, event in enumerate(events, 1)]
    if kinds[0] != "input" or kinds[-1] != "terminal" or kinds.count("input") != 1 or kinds.count("terminal") != 1:
        raise ValueError(f"{label}必须以唯一用户输入开始、以唯一轮次终态结束")
    if events[-1]["state"] == "succeeded" and "assistant" not in kinds:
        raise ValueError(f"{label}成功终态前缺少助手正文")


def validate_disposition(row, label):
    exact_fields(row, ("id", "paths", "behavior", "committed", "state", "local", "reason", "impact", "evidence"), label)
    paths = row["paths"]
    if not isinstance(paths, list) or not paths or not all(isinstance(path, str) for path in paths):
        raise ValueError(f"{label}缺少变更路径")
    if len(paths) != len(set(paths)):
        raise ValueError(f"{label}含重复变更路径")
    if not all(is_text(row[field]) for field in ("id", "behavior", "local", "reason", "impact")):
        raise ValueError(f"{label}的标识、行为、映射、原因和影响不能为空")
    if type(row["committed"]) is not bool or row["state"] not in STATES:
        raise ValueError(f"{label}的承诺标记或处置状态无效")
    evidence = row["evidence"]
    if row["state"] == "verified":
        exact_fields(evidence, ("upstream", "local"), f"{label}对照证据")
        for side, trace in evidence.items():
            validate_trace(trace, f"{label} {side} 轨迹")
    elif evidence is not None:
        raise ValueError(f"{label}只有待核验的行为对照可附轨迹")


def dispositions(manifest, changes):
    exact_fields(manifest, ("version", "base", "candidate", "dispositions"), "处置清单")
    version_one(manifest["version"], "处置清单")
    if any(manifest[key] != changes[key] for key in ("base", "candidate")):
        raise ValueError("处置清单与对账提交不一致")
    rows = manifest["dispositions"]
    if not isinstance(rows, list):
        raise ValueError("处置记录必须是数组")
    expected = {row["id"]: set(row["paths"]) for row in changes["changes"]}
    remaining = {identifier: paths.copy() for identifier, paths in expected.items()}
    records = {}
    for index, row in enumerate(rows, 1):
        validate_disposition(row, f"处置项 {index}")
        identifier = row["id"]
        key = identifier, row["behavior"]
        paths = set(row["paths"])
        if key in records or not paths <= expected.get(identifier, set()):
            raise ValueError(f"处置项重复或含不在待核清单中的标识或路径：{key!r}")
        records[key] = row
        remaining[identifier] -= paths
    return records, [{"id": identifier, "paths": sorted(paths)} for identifier, paths in remaining.items() if paths]


def live_failure(evidence):
    if evidence is None:
        return {"code": "public_entrypoint_evidence_missing"}
    for side, trace in evidence.items():
        validate_trace(trace, f"实际入口 {side}")
    if evidence["upstream"] != evidence["local"] or evidence["upstream"]["events"] != expected_events():
        return {"code": "public_entrypoint_behavior_mismatch", "behavior": BEHAVIOR}
    return None


def evaluate(manifest, changes, live=None):
    records, missing = dispositions(manifest, changes)
    live_issue = live_failure(live)
    blockers = [live_issue] if live_issue else []
    if missing:
        blockers.append({"code": "audit_incomplete"})
    for change in changes["changes"]:
        if change["id"].startswith("unclassified:"):
            blockers.append({"code": "unclassified_change", "id": change["id"]})
    matches, proven = [], []
    for (identifier, behavior), row in sorted(records.items()):
        key = {"id": identifier, "behavior": behavior}
        if row["state"] != "verified":
            if row["committed"]:
                blockers.append({"code": "committed_behavior_unverified", **key})
            continue
        evidence = row["evidence"]
        if evidence["upstream"] != evidence["local"]:
            blockers.append({"code": "behavior_mismatch", **key})
            continue
        matches.append(key)
        if row["committed"]:
            if not live_issue and behavior == BEHAVIOR and evidence == live:
                proven.append(key)
            else:
                blockers.append({"code": "committed_behavior_live_evidence_missing", **key})
    return {
        **changes,
        "audit": {"candidate": None if missing else changes["candidate"], "missing": missing},
        "live": live,
        "release": {"passed": not blockers, "behaviors": proven if not blockers else [], "blockers": blockers},
        "internal_matches": matches,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inventory", "audit", "release"))
    parser.add_argument("repository", type=Path, help="上游本地仓库的根目录")
    parser.add_argument("base", help="基线完整提交 ID")
    parser.add_argument("candidate", help="候选完整提交 ID")
    parser.add_argument("manifest", type=Path, nargs="?", help="audit 和 release 所需的 JSON 处置清单")
    parser.add_argument("--upstream-build", type=Path, help="候选提交的可信隔离构建根目录")
    parser.add_argument("--node", type=Path, help="上游发布入口使用的 Node 可执行文件")
    parser.add_argument("--local-cli", type=Path, help="已从本地 wheel 安装的 dsh-lua 命令")
    args = parser.parse_args()
    if (args.operation == "inventory") != (args.manifest is None):
        parser.error("audit 和 release 必须提供清单，inventory 不读取清单")
    entries = (args.upstream_build, args.node, args.local_cli)
    is_live = any(path is not None for path in entries)
    if is_live and (args.operation != "release" or not all(entries)):
        parser.error("仅 release 可以同时提供三个实际入口参数")
    try:
        changes = inventory(args.repository, args.base, args.candidate)
        report = changes
        if args.manifest is not None:
            manifest = parse_json(args.manifest.read_bytes())
            report = evaluate(manifest, changes)
            if is_live:
                report = evaluate(manifest, changes, capture(*entries))
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"无法对账：{error}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.operation == "release":
        return 0 if report["release"]["passed"] else 1
    return 1 if args.operation == "audit" and report["audit"]["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
