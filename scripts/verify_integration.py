"""Exercise the normal HTTP entry points and record measurements; no hand-filled PASS flags."""

import argparse, csv, hashlib, io, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8831")
    p.add_argument(
        "--out", type=Path, default=ROOT / "evidence/backend-regression.json"
    )
    p.add_argument("--project", default="yingmai")
    a = p.parse_args()
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    checks = []
    runs = {}
    overall = time.perf_counter()

    def query(verb, path, data=None, status=200, raw=False):
        blob = (
            json.dumps(data, ensure_ascii=False).encode() if data is not None else None
        )
        req = urllib.request.Request(
            a.url + "/api/v1" + path,
            data=blob,
            method=verb,
            headers={"Content-Type": "application/json"},
        )
        try:
            res = client.open(req, timeout=120)
        except urllib.error.HTTPError as e:
            res = e
        with res:
            body = res.read()
            code = res.status
        assert code == status, (verb, path, code, body[:400])
        return body if raw else json.loads(body)

    def record(name, value):
        checks.append({"check": name, "value": value})
        print(name, str(value)[:180], flush=True)
        save()

    def save():
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(
            json.dumps(
                {
                    "base": a.url,
                    "project": a.project,
                    "checks": checks,
                    "runs": runs,
                    "elapsed_s": time.perf_counter() - overall,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def wait(jid):
        started = time.monotonic()
        while time.monotonic() - started < 1200:
            j = query("GET", "/jobs/" + jid)
            if j["status"] in (
                "succeeded",
                "failed",
                "blocked",
                "cancelled",
                "interrupted",
            ):
                return j
            time.sleep(0.4)
        raise TimeoutError(jid)

    record("health", query("GET", "/health")["status"])
    capabilities = query("GET", "/capabilities")["items"]
    record(
        "runnable_capabilities",
        [
            (c["engine_id"], c["operation"])
            for c in capabilities
            if c["availability"] == "runnable_verified"
        ],
    )
    base_model = a.project + "-static"
    project = a.project
    b = query(
        "POST",
        "/jobs",
        {
            "project_id": project,
            "model_id": base_model,
            "operation": "simulate",
            "data_kind": "field",
        },
        409,
    )
    assert b["blockers"]
    record("field_gate", {"response": 409, "codes": [v["code"] for v in b["blockers"]]})
    b = query(
        "POST",
        "/jobs",
        {
            "project_id": project,
            "model_id": base_model,
            "operation": "build_network",
            "engine_id": "yingmai.static24",
            "parameters": {"invalid": True},
        },
        422,
    )
    record("unknown_parameter_validation", b["code"])
    p2 = query("POST", "/projects", {"name": "工作台验收 · 隔离项目"})
    iso = p2["id"]
    assert query("GET", "/projects/" + iso + "/models")["items"] == []
    query("GET", "/data/catalog?project_id=" + iso, status=409)
    query(
        "POST",
        f"/projects/{iso}/models",
        {"name": "cross", "parent_id": base_model},
        404,
    )
    record("project_isolation", iso)
    templates = query("GET", "/engineering/templates")["items"]
    record("engineering_templates", [v["role"] for v in templates])
    source = {
        "name": "单位校核.csv",
        "role": "trajectory",
        "unit": "m",
        "content": "well,md,x,y,z\nQC_ONLY,0,1,1,0\nQC_ONLY,2,1,1,2\n",
        "data_kind": "synthetic",
    }
    asset = query("POST", f"/projects/{iso}/assets", source)
    assert query("POST", f'/assets/{asset["id"]}/validate', {})["valid"]
    query("POST", f"/projects/{iso}/assets", dict(source, unit="bar"), 422)
    record(
        "asset_qc",
        {
            "rows": asset["qc"]["rows"],
            "sha256": asset["sha256"],
            "invalid_unit_rejected": True,
        },
    )
    ma = query(
        "POST",
        f"/projects/{iso}/models",
        {"name": "范围配置 v1", "data_kind": "real_index"},
    )
    mb = query(
        "POST",
        f"/projects/{iso}/models",
        {"name": "范围配置 v2", "parent_id": ma["id"]},
    )
    assert mb["version"] == 2
    record("immutable_versions", [ma["id"], mb["id"]])
    query("PATCH", "/projects/" + iso, {"status": "archived"})
    query("POST", f"/projects/{iso}/configs", {"name": "拒绝写入"}, 409)
    record("archive_read_only", True)
    gu = query("GET", "/data/node?id=1")
    record("full_node", {"id": gu["id"], "kind": gu["kind"], "model": gu["model"]})
    begin = time.perf_counter()
    binary = query("GET", "/data/scene?view=network&limit=10000&format=ndg1", raw=True)
    assert binary[:4] == b"NDG1"
    record(
        "wire_10000", {"bytes": len(binary), "elapsed_s": time.perf_counter() - begin}
    )
    for cap in capabilities:
        if cap["availability"] != "runnable_verified":
            continue
        eid = cap["engine_id"]
        kind = cap["supported_data_kinds"][0]
        mid = project + ("-synthetic" if kind == "synthetic" else "-static")
        j = query(
            "POST",
            "/jobs",
            {
                "project_id": project,
                "model_id": mid,
                "engine_id": eid,
                "operation": cap["operation"],
                "parameters": {},
            },
            202,
        )
        jid = j["id"]
        r = wait(jid)
        run = {
            "id": jid,
            "status": r["status"],
            "error": r["error"],
            "hash": r["request_hash"],
            "data_kind": kind,
        }
        runs[eid] = run
        if r["status"] == "succeeded":
            m = query("GET", f"/jobs/{jid}/manifest")
            arts = query("GET", f"/jobs/{jid}/artifacts")["items"]
            assert arts
            exemplar = next((x for x in arts if x["path"].endswith(".json")), arts[0])
            f = query("GET", "/artifacts/" + exemplar["id"] + "/download", raw=True)
            assert hashlib.sha256(f).hexdigest() == exemplar["sha256"]
            run.update(
                metrics=m["metrics"],
                artifacts=len(arts),
                digest_verified=exemplar["path"],
            )
        ev = query("GET", f"/jobs/{jid}/events")["items"]
        assert [v["seq"] for v in ev] == sorted(set(v["seq"] for v in ev))
        run["resources"] = [v["body"] for v in ev if v["kind"] == "resources"]
        print(eid, r["status"], r["error"], flush=True)
        save()
    cancel_req = {
        "project_id": project,
        "model_id": base_model,
        "engine_id": "yingmai.full_graph",
        "operation": "graph_inspect",
    }
    j = query("POST", "/jobs", cancel_req, 202)
    query("POST", "/jobs/" + j["id"] + "/cancel", {})
    c = wait(j["id"])
    assert c["status"] == "cancelled"
    assert not query("GET", "/jobs/" + j["id"] + "/artifacts")["items"]
    record("cancel_no_partial_artifact", c["id"])
    retry = query("POST", "/jobs/" + j["id"] + "/retry", {}, 202)
    r = wait(retry["id"])
    assert r["status"] == "succeeded" and r["parent_job_id"] == j["id"]
    record(
        "retry_new_attempt", {"parent": j["id"], "id": r["id"], "attempt": r["attempt"]}
    )
    export = query("GET", f"/projects/{iso}/export", raw=True)
    with zipfile.ZipFile(io.BytesIO(export)) as z:
        assert z.testzip() is None and any(
            x.startswith("assets/") for x in z.namelist()
        )
        record("export", z.namelist())
    assert runs and all(v["status"] == "succeeded" for v in runs.values()), list(
        (k, v["status"]) for k, v in runs.items()
    )
    save()


if __name__ == "__main__":
    main()
