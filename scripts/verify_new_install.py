"""Unpack to a fresh Windows directory, start from its CMD launcher, test storage failures and recovery."""

import argparse, hashlib, json, sqlite3, os, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    a = argparse.ArgumentParser()
    a.add_argument("package", type=Path)
    a.add_argument("--port", type=int, default=8856)
    a.add_argument(
        "--evidence", type=Path, default=ROOT / "evidence/新目录运行记录.json"
    )
    args = a.parse_args()
    install_parent = Path(tempfile.mkdtemp(prefix="NODSIM 独立解压验收 "))
    print("New directory:", install_parent, flush=True)
    with zipfile.ZipFile(args.package) as z:
        for member in z.infolist():
            path = (install_parent / member.filename).resolve()
            assert path.is_relative_to(install_parent.resolve())
            z.extract(member, install_parent)
    install = install_parent / "NODSIM_System_V2.0"
    manifest = json.loads(
        (install / "release-manifest.json").read_text(encoding="utf8")
    )
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    out = args.evidence
    evidence = {
        "source_archive": args.package.name,
        "portable_python": str(Path("runtime/python.exe")),
        "fresh_directory": install_parent.name,
        "port": args.port,
        "checks": [],
    }
    url = f"http://127.0.0.1:{args.port}/api/v1"

    def record(label, data):
        evidence["checks"].append({"check": label, "value": data})
        out.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(label, str(data)[:180], flush=True)

    def request(method, path, b=None, expected=200, raw=False):
        data = (
            b
            if isinstance(b, bytes)
            else json.dumps(b).encode() if b is not None else None
        )
        req = urllib.request.Request(
            url + path,
            data=data,
            method=method,
            headers={
                "Content-Type": (
                    "application/zip" if isinstance(b, bytes) else "application/json"
                )
            },
        )
        try:
            res = client.open(req, timeout=45)
        except urllib.error.HTTPError as error:
            res = error
        with res:
            status = res.status
            body = res.read()
        assert status == expected, (status, path, body[:300])
        return body if raw else json.loads(body)

    def cmd(script, *args):
        # Invoke the actual double-click script with an explicit argument list in this installation.
        proc = subprocess.run(
            [str(install / script), *args],
            cwd=install,
            timeout=90,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert proc.returncode == 0, proc.stdout
        return proc.stdout.decode("utf-8", "replace")[-150:]

    def wait(jid):
        for _ in range(900):
            job = request("GET", "/jobs/" + jid)
            if job["status"] in (
                "succeeded",
                "failed",
                "cancelled",
                "blocked",
                "interrupted",
            ):
                return job
            time.sleep(0.15)
        raise TimeoutError(jid)

    def submit():
        return request(
            "POST",
            "/jobs",
            {
                "project_id": "yingmai",
                "model_id": "yingmai-static",
                "operation": "graph_inspect",
                "engine_id": "yingmai.full_graph",
            },
            202,
        )["id"]

    def start():
        cmd("启动平台.cmd", "--no-open", "--port", str(args.port))
        return request("GET", "/health")

    def stop():
        cmd("停止平台.cmd")

    for name in [
        "runtime/python.exe",
        "server/app.py",
        "core/cli.py",
        "web/index.html",
        "datahub/api.py",
    ]:
        assert (
            hashlib.sha256((install / name).read_bytes()).hexdigest()
            == manifest[name]["sha256"]
        )
    record("unpacked_app_files", len(manifest))

    def run_bundled(*args_to_run):
        output = subprocess.run(
            [str(install / "runtime/python.exe"), "-X", "utf8", *args_to_run],
            cwd=install,
            timeout=90,
            capture_output=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert output.returncode == 0, output.stderr + output.stdout

    run_bundled(
        "-c",
        "from server.store import Store; s=Store('workspace'); s.new_project({'name':'V1 retained project'})",
    )
    staged_db = install / "workspace/platform.sqlite3"
    with sqlite3.connect(staged_db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    health = start()
    record("one_click_start", health["status"])
    assert health["version"] == "2.0.0"
    try:
        with sqlite3.connect(staged_db) as conn:
            schema_version = conn.execute("PRAGMA user_version").fetchone()[0]
            assert schema_version == 2
        assert any(
            p["name"] == "V1 retained project"
            for p in request("GET", "/projects")["items"]
        )
        record(
            "v1_database_migration",
            {"from": 1, "to": schema_version, "retained_project": True},
        )
        run_bundled(
            "scripts/verify_v2_http.py", "--url", f"http://127.0.0.1:{args.port}"
        )
        actual = json.loads(
            (install / "evidence/V2接口端到端.json").read_text(encoding="utf-8")
        )
        record("portable_v2_end_to_end", actual)
        with client.open(f"http://127.0.0.1:{args.port}/", timeout=6) as home:
            assert home.status == 200
        cat = request("GET", "/data/catalog")
        record(
            "portable_catalog",
            {"attributes": len(cat["attributes"]), "nodes": cat["counts"].get("nodes")},
        )
        j = submit()
        got = wait(j)
        assert got["status"] == "succeeded", got
        result = request("GET", f"/jobs/{j}/manifest")
        record(
            "portable_full_graph",
            {
                "job": j,
                "nodes": result["metrics"]["nodes"],
                "edges": result["metrics"]["edges"],
            },
        )
        assert request("GET", "/jobs/" + j + "/view")["kind"] == "topology"
        # Simulate a commit destination collision inside this temporary job directory only.
        j = submit()
        folder = install / "workspace/runs" / j
        for _ in range(200):
            if folder.exists():
                break
            time.sleep(0.01)
        (folder / "published").mkdir()
        (folder / "published" / "occupied.txt").write_text(
            "QA: existing output directory", encoding="ascii"
        )
        failed = wait(j)
        assert failed["status"] == "failed", failed["status"]
        assert not request("GET", f"/jobs/{j}/artifacts")["items"]
        record(
            "real_failed_commit",
            {"id": j, "status": failed["status"], "error": failed["error"]},
        )
        retry = request("POST", f"/jobs/{j}/retry", {}, 202)
        assert wait(retry["id"])["status"] == "succeeded"
        record("retry_after_failure", {"parent": j, "new": retry["id"]})
        data = request("GET", "/projects/yingmai/export", raw=True)
        cloned = request("POST", "/projects/import", data)
        assert cloned["id"] != "yingmai"
        record(
            "zip_round_trip",
            {
                "bytes": len(data),
                "id": cloned["id"],
                "artifacts": len(
                    request("GET", f'/projects/{cloned["id"]}/results')["items"]
                ),
            },
        )
        stop()
        record("one_click_stop", not (install / "workspace/instance.json").exists())
        start()
        assert request("GET", "/jobs/" + j)["status"] == "failed"
        record("restart_reopens_committed_history", True)
        # A controlled crash affects only this disposable deployment created by this script.
        j = submit()
        running = None
        for _ in range(150):
            v = request("GET", "/jobs/" + j)
            if v.get("pid") and v["status"] == "running":
                running = v
                break
            time.sleep(0.025)
        assert running is not None
        import psutil

        inst = json.loads(
            (install / "workspace/instance.json").read_text(encoding="utf8")
        )
        proc = psutil.Process(inst["pid"])
        assert Path(proc.exe()).samefile(install / "runtime/python.exe") and Path(
            inst["root"]
        ).samefile(install)
        proc.kill()
        proc.wait(timeout=8)
        start()
        row = request("GET", "/jobs/" + j)
        assert row["status"] == "interrupted", row
        record("interrupted_job_after_process_loss", {"id": j, "status": row["status"]})
    finally:
        try:
            stop()
            record("final_stop", True)
        except Exception as error:
            record("final_stop_error", str(error))
    archive = install_parent / "backup.zip"
    recovered = install_parent / "restored-workspace"
    run_bundled("scripts/workspace_backup.py", "backup", str(archive))
    run_bundled(
        "scripts/workspace_backup.py",
        "restore",
        str(archive),
        "--workspace",
        str(recovered),
    )
    with sqlite3.connect(recovered / "platform.sqlite3") as c:
        totals = {
            table: c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in (
                "projects",
                "v2_configs",
                "v2_edit_versions",
                "workflow_v2_results",
            )
        }
    assert (
        totals["v2_configs"]
        and totals["v2_edit_versions"]
        and totals["workflow_v2_results"]
    )
    record("v2_workspace_archive_roundtrip", totals)
    # Keep install files for audit; cleanup is not required for validation.


if __name__ == "__main__":
    main()
