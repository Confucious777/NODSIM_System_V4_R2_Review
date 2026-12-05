"""Run V1 compatibility evidence and verify the original V2 rubric in place.

Run with the included interpreter from the release being audited. Workspace and
subprocess output are confined to evidence/acceptance. No browser is opened.
"""

import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/acceptance"
V1 = ROOT.with_name("NODSIM_System_V1.0")
HANDOFF = ROOT / "handoff_v2"
MANIFEST_SHA256 = "985269ab5c437efdf752f6faf1791e9b95352a5d9c86f078d5fcbc13a58ddb12"
RUBRICS = (("handoff/03_验收/系统验收清单.csv", "功能", "范围", "S", 30),
           ("handoff_v2/03_验收/系统V2.0新增验收清单.csv", "任务", "发布阶段", "V2-", 51))
STATES = {"PASS", "FAIL", "BLOCKED", "RESERVED", "NOT_APPLICABLE"}
PY = [sys.executable, "-X", "utf8", "-B"]
CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def relative(path):
    return path.relative_to(ROOT).as_posix()


def resolve_inside(base, name):
    parts = Path(name)
    require(not parts.is_absolute() and not parts.drive and ".." not in parts.parts, f"Invalid path: {name}")
    path = (base / parts).resolve()
    require(path.is_relative_to(base.resolve()), f"Out of scope: {path}")
    return path


def receipt(path):
    return {"file": relative(path), "sha256": digest(path), "bytes": path.stat().st_size}


def verify_manifest():
    source = HANDOFF / "SHA256_manifest.json"
    expected = read_json(source)
    actual = {p.relative_to(HANDOFF).as_posix() for p in HANDOFF.rglob("*") if p.is_file()} - {source.name}
    files = []
    for name, sha256 in expected.items():
        path = resolve_inside(HANDOFF, name)
        seen = digest(path) if path.is_file() else None
        files.append({"path": name, "expected": sha256, "actual": seen, "match": sha256 == seen})
    pin = digest(source)
    return {
        "status": "PASS" if pin == MANIFEST_SHA256 and len(files) == 23 and actual == set(expected)
        and all(row["match"] for row in files) else "FAIL",
        "manifest": relative(source), "expected_manifest_sha256": MANIFEST_SHA256,
        "actual_manifest_sha256": pin, "manifest_entries": len(files),
        "files_matching": sum(row["match"] for row in files), "extra_files": sorted(actual - set(expected)),
        "missing_files": sorted(set(expected) - actual), "files": files,
    }


def compare_v1():
    # Compare compatibility inputs and implementation only. The V2 server/UI may change.
    folders = ("core", "core_resources", "datahub", "datasets/datahub-v1")
    result = {}
    def inventory(root, folder):
        return {p.relative_to(root).as_posix(): p for p in (root / folder).rglob("*") if p.is_file()
                and "__pycache__" not in p.parts and p.suffix != ".pyc"
                and not p.relative_to(root).is_relative_to(Path("core/tests/replayed-final"))}
    for folder in folders:
        original = inventory(V1, folder)
        current = inventory(ROOT, folder)
        files = []
        for name in sorted(original.keys() & current.keys()):
            v1_sha256, v2_sha256 = digest(original[name]), digest(current[name])
            files.append({"path": name, "v1": v1_sha256, "v2": v2_sha256, "match": v1_sha256 == v2_sha256})
        extra, missing = sorted(current.keys() - original.keys()), sorted(original.keys() - current.keys())
        status = "PASS" if files and not extra and not missing and all(f["match"] for f in files) else "FAIL"
        result[folder] = {"status": status, "matched": sum(f["match"] for f in files),
                          "compared": len(files), "extra": extra, "missing": missing, "files": files,
                          "excluded": ["__pycache__", "*.pyc", "core/tests/replayed-final (V1 generated replay) "]}
    return result


def process(out, name, args, env, timeout=1200, expected=0):
    log = out / (name + ".log")
    start = time.perf_counter()
    code = None
    error = None
    with log.open("wb") as stream:
        try:
            proc = subprocess.run(args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                  stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            code = proc.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
    result = {"status": "PASS" if code == expected else "FAIL", "argv": args,
              "exit": code, "expected_exit": expected, "error": error,
              "seconds": round(time.perf_counter() - start, 3), "log": receipt(log)}
    print(f'{name}: {result["status"]}', flush=True)
    return result


def query(port, route, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/{route}", data=data,
                                 headers={"Content-Type": "application/json"})
    with CLIENT.open(req, timeout=3) as response:
        return json.load(response)



def api_snapshot(port, outfile):
    report = {}
    for key, path in {
        "health": "health",
        "capabilities_v1": "capabilities",
        "capabilities_v2": "v2/capabilities",
        "config_schemas_v2": "v2/config-schema",
        "openapi": "openapi.json",
        "workflow_templates": "workflows/templates",
    }.items():
        try:
            report[key] = {"http_status": 200, "body": query(port, path)}
        except urllib.error.HTTPError as error:
            report[key] = {"http_status": error.code, "error": str(error.reason)}
    write_json(outfile, report)
    return receipt(outfile)



def verify_http_gate(port, outfile):
    """Check request validation through the normal HTTP entry in an isolated workspace."""
    checks = []

    def send(route, payload, expected):
        try:
            body = query(port, route, payload)
            status = 200
        except urllib.error.HTTPError as error:
            with error:
                status, body = error.code, json.load(error)
        checks.append({"route": route, "expected": expected, "status": status, "response": body})
        write_json(outfile, checks)
        require(status == expected, f"Expected HTTP {expected}, received {status} for {route}")
        return body

    project = send("projects", {"name": "V2 门禁验收临时项目"}, 200)["id"]
    model = send(f"projects/{project}/models", {"name": "测试索引模型", "data_kind": "real_index"}, 200)
    config = {"kind": "registration", "name": "验收配置", "model_id": model["id"],
              "data_kind": "real_index", "parameters": {}, "inputs": []}
    accepted = send(f"projects/{project}/v2-configs", config, 200)
    require(accepted["gate"]["ready"] is False, "Unvalidated configuration was marked ready")
    send(f"projects/{project}/v2-configs", {**config, "ready": True}, 422)
    send(f"projects/{project}/v2-configs", {**config, "model_id": "yingmai-static"}, 404)
    templates = query(port, "workflows/templates")["templates"]
    stage = next(t["stage"] for t in templates if t["stage_id"] == "build_network")
    stale = {**stage, "config": {"model_id": model["id"], "model_version": model["version"] + 1}}
    request = {"schema_version": "2.0-workflow", "project_id": project, "workflow_id": "audit-gate-stale",
               "stages": [stale]}
    send("workflows", request, 409)
    require(not query(port, f"workflows?project_id={project}")["items"], "Rejected workflow was registered")
    write_json(outfile, {"status": "PASS", "checks": checks, "rejects_without_registration": True})
    return receipt(outfile)


def platform_http(out, env, workspace, *, gate_only=False):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    control = PY + [str(ROOT / "scripts/control.py")]
    flags = ["--workspace", str(workspace), "--port", str(port)]
    result = {"environment": process(out, "environment", control + ["check"] + flags, env),
              "start": process(out, "platform-start", control + ["start", "--no-open"] + flags, env, 45)}
    try:
        if result["start"]["status"] == "PASS":
            result["health"] = query(port, "health")
            result["api_snapshot"] = api_snapshot(port, out / "api-snapshot.json")
            if gate_only:
                result["gate"] = verify_http_gate(port, out / "v2-http-gate.json")
                return result
            verification = out / "v1-http-results.json"
            result["integration"] = process(out, "v1-http", PY + [str(ROOT / "scripts/verify_integration.py"),
                                            "--url", f"http://127.0.0.1:{port}", "--out", str(verification)], env)
            if verification.is_file():
                result["integration"]["metrics"] = receipt(verification)
    finally:
        if (workspace / "instance.json").is_file():
            result["stop"] = process(out, "platform-stop", control + ["stop"] + flags, env, 45)
        if (workspace / "server.log").is_file():
            # Keep the transient instance registration (including its control key) out of published evidence.
            (out / "platform-server.log").write_bytes((workspace / "server.log").read_bytes())
            result["server_log"] = receipt(out / "platform-server.log")
        try:
            query(port, "health")
        except urllib.error.URLError:
            result["stopped"] = not (workspace / "instance.json").is_file()
        else:
            result["stopped"] = False
    return result


def v1_core_runs(out, env):
    scoped = out / "v1-core-results"
    scoped.mkdir()
    # smoke.py confines output to TESTS and also locates request fixtures there.
    # Copy the fixture bytes into the audit tree and use the exact existing harness.
    requests = scoped / "requests"
    requests.mkdir()
    for fixture in (ROOT / "core/tests/requests").glob("*.json"):
        (requests / fixture.name).write_bytes(fixture.read_bytes())
    command = "import sys; from pathlib import Path; import core.tests.smoke as m; m.TESTS=Path(sys.argv.pop(1)); m.main()"
    return process(out, "v1-core-smoke", PY + ["-c", command, str(scoped), "--out", str(scoped / "results")], env)


def baseline(run_id, groups):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", run_id), "Invalid run ID")
    out = resolve_inside(EVIDENCE, run_id)
    out.mkdir(parents=True, exist_ok=False)
    report = {"kind": "V1 compatibility and original handoff audit", "recorded_at": datetime.now().astimezone().isoformat(),
              "root": str(ROOT), "python": sys.version, "platform": platform.platform(), "groups": groups, "checks": {}}
    write_json(out / "handoff-integrity.json", verify_manifest())
    report["handoff"] = receipt(out / "handoff-integrity.json")
    checks = report["checks"]
    with tempfile.TemporaryDirectory(prefix="scratch-", dir=out) as name:
        work = Path(name)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", TEMP=name, TMP=name,
                   MPLCONFIGDIR=str(work / "matplotlib"))
        if "core" in groups:
            test = "import sys,unittest; from pathlib import Path; import core.tests.test_contract as m; m.TESTS=Path(sys.argv.pop()); sys.exit(not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(m)).wasSuccessful())"
            checks["core_contract"] = process(out, "v1-core-contract", PY + ["-c", test, name], env)
            checks["core_smoke"] = v1_core_runs(out, env)
        if "datahub" in groups:
            checks["datahub"] = process(out, "v1-datahub", PY + ["-m", "unittest", "datahub.test_datahub", "datahub.test_evidence", "-v"], env)
        if "platform" in groups:
            checks["platform_v1_unit"] = process(out, "platform-v1-unit", PY + ["-m", "unittest", "tests.test_store", "tests.test_transfer", "-v"], env)
            checks["platform_unit"] = process(out, "platform-unit", PY + ["-m", "unittest", "discover", "-s", "tests", "-v"], env)
            checks["v1_http"] = platform_http(out, env, work / "platform")
        if "gate" in groups:
            checks["v2_http"] = platform_http(out, env, work / "gate-instance", gate_only=True)
        if "copies" in groups:
            write_json(out / "v1-copy-integrity.json", compare_v1())
            report["copy_integrity"] = receipt(out / "v1-copy-integrity.json")
            checks["original_workflow_schema"] = process(out, "original-workflow-schema", PY + [str(HANDOFF / "04_参考程序/check_workflow.py")], env)
    write_json(out / "run.json", report)
    print(relative(out / "run.json"), flush=True)
    healthy = read_json(out / "handoff-integrity.json")["status"] == "PASS"
    if "copies" in groups:
        healthy &= all(v["status"] == "PASS" for v in read_json(out / "v1-copy-integrity.json").values())
    for key, block in checks.items():
        if key == "v1_http":
            healthy &= block["stopped"] and all(block.get(k, {}).get("status") == "PASS"
                                                 for k in ("environment", "start", "integration", "stop"))
        elif key == "v2_http":
            healthy &= block["stopped"] and "gate" in block
        else:
            healthy &= block["status"] == "PASS"
    return 0 if healthy else 1



def original_rows():
    all_rows = []
    for name, title, stage, prefix, count in RUBRICS:
        with (ROOT / name).open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        expected = [f"{prefix}{i:02}" for i in range(1, count + 1)]
        require([row["ID"] for row in rows] == expected, f"Unexpected row IDs: {name}")
        all_rows.extend({"id": row["ID"], "stage": row[stage], "task": row[title], "original_criterion": row["验收条件"]}
                        for row in rows)
    return all_rows


def make_report():
    snapshot_path = EVIDENCE / "sources.json"
    decisions_path = EVIDENCE / "decisions.psv"
    sources = read_json(snapshot_path)
    inputs = [snapshot_path, decisions_path, ROOT / "scripts/check_v2_acceptance.py"]
    inputs.extend(ROOT / rubric[0] for rubric in RUBRICS)
    for name, paths in sources.items():
        require(isinstance(paths, list) and all(isinstance(p, str) for p in paths), f"Invalid source entry: {name}")
        for path in paths:
            resolved = resolve_inside(ROOT, path)
            require(resolved.is_file(), f"Listed source file unavailable: {path}")
            inputs.append(resolved)
    with decisions_path.open(encoding="utf-8-sig", newline="") as file:
        decisions = list(csv.DictReader(file, delimiter="|"))
    original = original_rows()
    require([d["ID"] for d in decisions] == [r["id"] for r in original], "Decision order/IDs differ from original rubrics")
    for row, decision in zip(original, decisions):
        require(None not in decision and decision["status"] in STATES and decision["measurement"], f"Invalid row: {decision}")
        names = decision["evidence"].split(",")
        paths = list(dict.fromkeys(path for name in names for path in sources[name]))
        missing = [name for name in names if not sources[name]]
        status, reason = decision["status"], decision["open_condition"] or ""
        require(status == "PASS" or reason, f"Missing limitation: {row['id']}")
        require(status != "PASS" or (not missing and paths), f"PASS without all listed evidence: {row['id']}")
        row.update(status=status, measurements=decision["measurement"], evidence=paths,
                   pending_evidence=missing, reason=reason)
    levels = {}
    previous_released = True
    for level in "ISF":
        eligible = [r for r in original if r["stage"] in (level, "ALL")]
        # Original V2 requirements govern the label. V3 reservation is intentional.
        unmet = [r["id"] for r in eligible if r["status"] != "PASS" and r["id"] != "V2-51"]
        released = previous_released and not unmet
        levels[level] = {"status": "PASS" if released else "BLOCKED", "unmet_ids_in_stage_and_all": unmet,
                         "prerequisite_stage_passed": previous_released}
        previous_released = released
    summary = {"generated_at": datetime.now().astimezone().isoformat(), "root": str(ROOT),
               "original_handoff_status": verify_manifest()["status"],
               "row_count": len(original), "status_counts": dict(Counter(r["status"] for r in original)),
               "release_levels": levels, "rows": original,
               "input_receipts": [receipt(p) for p in sorted(set(inputs))]}
    require(summary["original_handoff_status"] == "PASS", "Cannot release report using a modified handoff")
    write_json(EVIDENCE / "acceptance_summary.json", summary)
    csv_path = ROOT / "docs/逐项验收_V2清单.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("ID", "范围或发布阶段", "任务", "原始验收条件", "状态", "实测值与阶段性证据", "证据路径", "阻塞或失败原因"))
        writer.writerows((r["id"], r["stage"], r["task"], r["original_criterion"], r["status"], r["measurements"],
                          " ".join(r["evidence"]), r["reason"]) for r in original)
    doc = ["# NODSIM System V2.0 逐项验收报告", "", f"证据快照 `{summary['generated_at']}`。", "",
           "按原始清单复核 V1 的 S01–S30 和 V2 的 V2-01–V2-51，共 81 项。新算法的集成和运行延期。计算项按完整原条件判级，保留平台阶段性证据。", "",
           "| 发布级别 | 结论 | 本级与通用未闭合条件 |", "|---|---|---|",
           *(f"| V2.0-{key} | **{value['status']}** | {', '.join(value['unmet_ids_in_stage_and_all']) or '无'} |" for key, value in levels.items()), "",
           "I → S → F 逐级依赖。V3 接口预留本身独立记录。", "",
           " · ".join(f"{key} {summary['status_counts'].get(key, 0)}" for key in ("PASS","FAIL","BLOCKED","RESERVED","NOT_APPLICABLE")), "",
           "原交接 23/23 文件 SHA256 匹配。复测命令、逐文件摘要、数组对照、引擎日志和证据路径见验收证据目录。", "",
           "- [逐项 CSV](逐项验收_V2清单.csv)",
           "- [机器可读验收记录](../evidence/acceptance/acceptance_summary.json)",
           "- [验收口径与已知限制](../evidence/acceptance/method-and-limitations.md)",
           "- [现场和算法资料缺项](../evidence/acceptance/data_gap_register.csv)", "",
           "## V1 兼容性与 V2 原始条件逐项记录", "",
           "| ID | 任务及原始条件 | 状态 | 证据摘要 | 待补条件 |", "|---|---|---|---|---|"]
    def markdown(text):
        return text.replace("|", "\\|").replace("\n", " ")
    for row in original:
        links = " ".join(f"[证据{index}](<../{name}>)" for index, name in enumerate(row["evidence"], 1))
        note = " ".join((markdown(row["measurements"]), links)).strip()
        doc.append(f"| {row['id']} | {markdown(row['task'])}。{markdown(row['original_criterion'])} | **{row['status']}** | {note} | {markdown(row['reason']) or '—'} |")
    (ROOT / "docs/逐项验收_V2报告.md").write_text("\n".join(doc) + "\n", encoding="utf-8")
    print("81 row report generated:", summary["status_counts"], flush=True)
    return 0


def verify_report():
    summary = read_json(EVIDENCE / "acceptance_summary.json")
    require(verify_manifest()["status"] == "PASS", "Handoff pin failed")
    require(summary["original_handoff_status"] == "PASS", "Missing original handoff result")
    with (ROOT / "docs/逐项验收_V2清单.csv").open(encoding="utf-8-sig", newline="") as file:
        published = list(csv.DictReader(file))
    original = original_rows()
    require(len(summary["rows"]) == len(published) == summary["row_count"] == len(original) == 81, "Report row count differs")
    seen = {item["file"] for item in summary["input_receipts"]}
    for r, decision, pub in zip(original, summary["rows"], published):
        require(all(decision[k] == v for k, v in r.items()), f"Changed original rubric: {r['id']}")
        require((pub["ID"], pub["任务"], pub["原始验收条件"], pub["状态"], pub["实测值与阶段性证据"], pub["证据路径"], pub["阻塞或失败原因"]) ==
                (r["id"], r["task"], r["original_criterion"], decision["status"], decision["measurements"],
                 " ".join(decision["evidence"]), decision["reason"]), f"CSV mismatch: {r['id']}")
        require(set(decision["evidence"]) <= seen, f"Unpinned evidence: {r['id']}")
        require(decision["status"] in STATES and (decision["status"] == "PASS" or decision["reason"]),
                f"Invalid disposition: {r['id']}")
    for item in summary["input_receipts"]:
        path = resolve_inside(ROOT, item["file"])
        require(receipt(path) == item, f"Changed evidence: {item['file']}")
    require(summary["status_counts"] == dict(Counter(r["status"] for r in summary["rows"])), "Invalid status counts")
    previous_passed = True
    for level in "ISF":
        remaining = [r["id"] for r in summary["rows"] if r["stage"] in (level, "ALL") and r["id"] != "V2-51"
                     and r["status"] != "PASS"]
        release = summary["release_levels"][level]
        require(remaining == release["unmet_ids_in_stage_and_all"], f"Incorrect release gates: {level}")
        passes = previous_passed and not remaining
        require((release["status"] == "PASS") == passes, f"Incorrect release result: {level}")
        previous_passed = passes
    print("Verified original 23-entry manifest, 81 rubric rows, indexed evidence SHA256, CSV parity and release gates.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("baseline")
    run.add_argument("run_id")
    run.add_argument("groups", nargs="*", metavar="GROUP", help="core, datahub, platform, copies, gate (default: core, datahub, platform, copies)")
    sub.add_parser("report")
    sub.add_parser("verify")
    args = parser.parse_args()
    if args.action == "report":
        return make_report()
    if args.action == "verify":
        return verify_report()
    valid_groups = ["core", "datahub", "platform", "copies"]
    if any(group not in [*valid_groups, "gate"] for group in args.groups):
        parser.error("Unknown baseline group. Choose core, datahub, platform, copies or gate.")
    return baseline(args.run_id, args.groups or valid_groups)


if __name__ == "__main__":
    sys.exit(main())





