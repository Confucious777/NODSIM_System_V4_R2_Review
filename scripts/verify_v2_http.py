"""HTTP regression through both API generations. Use an isolated workspace by default."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.app import Application, Handler, LocalServer


def verify(base, outdir=None):
    report = {}
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(method, route, body=None, expected=200, raw=False):
        data = (
            json.dumps(body, ensure_ascii=False).encode("utf-8")
            if body is not None
            else None
        )
        req = urllib.request.Request(
            base + "/api/v1" + route,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = client.open(req, timeout=40)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status, content = response.status, response.read()
        assert status == expected, (method, route, status, content[:1200])
        return content if raw else json.loads(content)

    health = call("GET", "/health")
    assert health["version"] == "2.0.0" and health["schema_version"] == "1.0"
    specs = call("GET", "/openapi.json")["paths"]
    assert all(
        x in specs
        for x in (
            "/workflows",
            "/jobs/{id}/manifest",
            "/models/{id}/edit-drafts",
            "/projects/{id}/v2-export",
        )
    )
    report["version"] = health["version"]
    project = call(
        "POST", "/projects", {"name": "V2 编辑与工作流验证", "import_from": "yingmai"}
    )["id"]
    master = project + "-static"
    q = "?project_id=" + project
    origin = call("GET", "/data/catalog" + q)
    assert origin["counts"]["nodes"] == 355572 and len(origin["attributes"]) == 8
    report["real_index"] = {
        "nodes": origin["counts"]["nodes"],
        "attributes": len(origin["attributes"]),
    }
    assets = call("GET", f"/projects/{project}/assets")["items"]
    source = next(a for a in assets if a["role"] == "roi24")
    pin = {key: source[key] for key in ("role", "sha256")}
    pin["asset_id"] = source["id"]
    cfg = call(
        "POST",
        f"/projects/{project}/v2-configs",
        {
            "name": "真实索引建网配置",
            "kind": "static_model",
            "model_id": master,
            "data_kind": "real_index",
            "parameters": {"block_size": 16},
            "inputs": [pin],
        },
    )
    assert cfg["gate"]["status"] == "blocked" and cfg["config_hash"]
    report["configuration"] = {
        "id": cfg["id"],
        "config_hash": cfg["config_hash"],
        "blocker": cfg["gate"]["blockers"][0],
    }
    call(
        "POST",
        f"/projects/{project}/v2-configs",
        {"name": "伪造就绪", "kind": "physics", "ready": True},
        422,
    )
    call(
        "POST",
        f"/projects/{project}/v2-configs",
        {"name": "窜用模型", "kind": "physics", "model_id": "yingmai-static"},
        404,
    )
    call(
        "POST",
        "/jobs",
        {
            "project_id": project,
            "model_id": master,
            "operation": "simulate",
            "data_kind": "field",
        },
        409,
    )
    namespace = "fault_track__baseline"
    src = call("GET", f"/models/{master}/edit-source{q}&namespace={namespace}")
    d1 = call(
        "POST",
        f"/models/{master}/edit-drafts{q}",
        {"namespace": namespace, "base_hash": src["base_hash"], "actor": "软件验证"},
    )["id"]
    d2 = call(
        "POST",
        f"/models/{master}/edit-drafts{q}",
        {
            "namespace": namespace,
            "base_hash": src["base_hash"],
            "actor": "并发冲突验证",
        },
    )["id"]
    op = {
        "op": "merge",
        "node_ids": [2, 5],
        "reason": "核验局部同类对象聚合",
        "evidence": "fault_track__baseline 两对象共享面记录",
    }
    only = {"operations": [op]}
    pre = call("POST", f"/edit-drafts/{d1}/preview{q}", only)
    concurrent = call("POST", f"/edit-drafts/{d2}/preview{q}", only)
    assert (
        pre["before"]["assigned"] == pre["after"]["assigned"]
        and pre["before"]["nodes"] == pre["after"]["nodes"] + 1
    )
    merged = pre["events"][0]["after"]["node_ids"][0]
    version = call(
        "POST", f"/edit-drafts/{d1}/commit{q}", {"expected_hash": pre["expected_hash"]}
    )
    child = version["child_model_id"]
    call(
        "POST",
        f"/edit-drafts/{d2}/commit{q}",
        {"expected_hash": concurrent["expected_hash"]},
        409,
    )
    owned = call(
        "GET", f"/data/ownership{q}&model_version_id={child}&id={merged}&limit=2048"
    )
    raw = call(
        "GET",
        f"/data/scene{q}&model_version_id={child}&view=network&format=ndg1",
        raw=True,
    )
    assert raw[:4] == b"NDG1"
    call("GET", f"/data/dynamic{q}&model_version_id={child}", expected=409)
    report["manual_edit"] = {
        "child": child,
        "old_nodes": pre["before"]["nodes"],
        "new_nodes": pre["after"]["nodes"],
        "assigned": pre["after"]["assigned"],
        "merged_cells": len(owned["items"]),
        "ndg1_bytes": len(raw),
        "concurrent_commit": "409",
        "stale_dynamic": "409",
    }
    local = call("GET", "/workflows/templates")["items"]
    get_template = lambda name: dict(
        next(x["stage"] for x in local if x["operation"] == name)
    )
    qc = {**get_template("inspect_data"), "inputs": [pin]}
    model = {
        **get_template("build_network"),
        "depends_on": ["inspect_data"],
        "inputs": [
            {
                "role": "source_qc",
                "from_stage": "inspect_data",
                "output_role": "qc_report",
            }
        ],
    }
    simulate = {**get_template("simulate"), "depends_on": ["build_network"]}
    unique = "qc-platform-" + uuid.uuid4().hex[:8]
    work = {
        "schema_version": "2.0-workflow",
        "project_id": project,
        "workflow_id": unique,
        "stages": [qc, model, simulate],
    }
    call("POST", "/workflows", work, 202)
    for _ in range(160):
        detail = call("GET", f"/workflows/{unique}{q}")
        if detail["state"] in ("succeeded", "failed", "blocked", "cancelled"):
            break
        time.sleep(0.15)
    assert detail["state"] == "blocked", detail
    results = call("GET", f"/workflows/{unique}/results{q}")["items"]
    assert len(results) == 1 and results[0]["role"] == "qc_report", results
    payload = call(
        "GET", f'/workflows/{unique}/artifacts/{results[0]["id"]}/download{q}', raw=True
    )
    assert hashlib.sha256(payload).hexdigest() == results[0]["sha256"]
    events = call("GET", f"/workflows/{unique}/events{q}")["items"]
    summary = call("GET", f"/workflows/{unique}/export{q}")
    machine = json.dumps(summary, ensure_ascii=False)
    assert "ENGINE_RESERVED" in machine and "DEPENDENCY_BLOCKED" in machine
    call("GET", f"/workflows/{unique}?project_id=yingmai", expected=404)
    sample = outdir or ROOT / "evidence/V2实测工作流"
    sample.mkdir(parents=True, exist_ok=True)
    (sample / "qc_report.json").write_bytes(payload)
    (sample / "workflow.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["workflow"] = {
        "id": unique,
        "state": detail["state"],
        "events": len(events),
        "report_sha256": results[0]["sha256"],
    }
    bundle = call("GET", f"/projects/{project}/v2-export", raw=True)
    with zipfile.ZipFile(io.BytesIO(bundle)) as z:
        assert z.testzip() is None
        assert (
            any(n.endswith("snapshot.npz") for n in z.namelist())
            and "workflows.json" in z.namelist()
        )
        report["project_zip"] = {
            "entries": z.namelist(),
            "sha256": hashlib.sha256(bundle).hexdigest(),
            "bytes": len(bundle),
        }
    if outdir is not None:
        (outdir / "project-archive.zip").write_bytes(bundle)
        (outdir / "child-network.ndg1").write_bytes(raw)
        for name, result in [
            ("preview.json", pre),
            ("child-ownership.json", owned),
            ("child_version.json", version),
        ]:
            (outdir / name).write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    report["project"] = project
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.url:
        report = verify(args.url, args.artifacts)
    else:
        with tempfile.TemporaryDirectory(prefix="nodsim-v2-http-") as name, LocalServer(
            ("127.0.0.1", 0), Handler
        ) as server:
            server.app = Application(Path(name))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                report = verify(
                    f"http://127.0.0.1:{server.server_port}", args.artifacts
                )
            finally:
                server.shutdown()
                thread.join(5)
                server.app.close()
    (
        args.artifacts / "验证记录.json"
        if args.artifacts
        else ROOT / "evidence/V2接口端到端.json"
    ).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
