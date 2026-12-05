"""Exercise the v1 exporter and importer against independent, temporary stores."""

import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sqlite3
import stat
import struct
import tempfile
import time
import unittest
from unittest import mock
import warnings
import zipfile

from server.app import Application
from server.store import Fault, dumps, sha
from server import transfer


def export(app, pid):
    file = app.export(pid).path
    try:
        return file.read_bytes()
    finally:
        file.unlink()


def members(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def pack(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in entries:
            archive.writestr(name, value)
    return data.getvalue()


def change(entries, name, edit):
    data = json.loads(entries[name])
    edit(data)
    return {**entries, name: dumps(data).encode()}


class ProjectTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        app = cls.source = Application(Path(temp.name))
        cls.addClassCleanup(app.close)
        s = app.s
        cls.empty = export(app, s.new_project({"name": "空项目"})["id"])
        cls.baseline = export(app, "yingmai")
        pid = cls.origin = s.new_project({"name": "版本组", "import_from": "yingmai"})[
            "id"
        ]
        cls.csv = "\ufeffwell,md,x,y,z\r\n井A,0,1,2,3\r\n井A,2,3,4,5\r\n".encode()
        a = s.add_asset(
            pid,
            {
                "name": "轨迹.csv",
                "role": "trajectory",
                "unit": "m",
                "content": cls.csv.decode(),
            },
        )
        scope = s.add_object(
            pid,
            "scopes",
            {"name": "子域", "parent_id": pid + "-domain", "mask_asset_id": a["id"]},
        )
        model = s.add_object(
            pid,
            "models",
            {"name": "派生模型", "parent_id": pid + "-static", "scope_id": scope["id"]},
        )
        scenario = s.add_object(
            pid, "scenarios", {"name": "工况", "model_id": pid + "-static"}
        )
        cfg = s.add_object(
            pid,
            "configs",
            {
                "name": "原配置",
                "model_id": model["id"],
                "scope_id": scope["id"],
                "scenario_id": scenario["id"],
                "parameters": {"thresholds": [0, 0.125], "asset_ids": [a["id"]]},
            },
        )
        s.add_object(
            pid, "configs", {"name": "配置二", "parent_id": cfg["id"], "parameters": {}}
        )
        s.add_object(
            pid,
            "decisions",
            {"name": "审定", "config_id": cfg["id"], "note": "保留意见"},
        )
        j = app.worker.submit(
            {
                "project_id": pid,
                "model_id": pid + "-static",
                "scenario_id": scenario["id"],
                "engine_id": "yingmai.static24",
                "operation": "build_network",
            }
        )
        cls.jid = j["id"]
        end = time.monotonic() + 50
        while time.monotonic() < end:
            job = app.worker.get(cls.jid)
            if job["finished_at"]:
                break
            time.sleep(0.1)
        if job["status"] != "succeeded":
            raise AssertionError(f'Export fixture job: {job["status"]}, {job["error"]}')
        art = app.worker.artifacts(jid=cls.jid)[0]
        s.add_object(
            pid,
            "configs",
            {"name": "显示配置", "module": "history", "parameters": {"run": art["id"]}},
        )
        cls.selected_role = art["role"]
        s.update_project(pid, {"status": "archived"})
        cls.full = export(app, pid)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Application(Path(temp.name))
        self.addCleanup(self.app.close)
        self.s = self.app.s

    def snapshot(self):
        with self.s.db() as c:
            rows = {
                k: list(map(tuple, c.execute("SELECT * FROM " + k + " ORDER BY rowid")))
                for k in ("projects", "objects", "jobs", "events", "artifacts")
            }
        paths = {
            p.relative_to(self.s.base).as_posix()
            for p in self.s.base.rglob("*")
            if not p.name.startswith("platform.sqlite3")
        }
        return rows, paths

    def reject(self, payload, status=422):
        before = self.snapshot()
        with self.assertRaises(Fault) as failed:
            transfer.import_project(self.app, payload)
        self.assertEqual(failed.exception.status, status, str(failed.exception))
        self.assertEqual(self.snapshot(), before)

    def test_empty_and_baseline_round_trips(self):
        left = transfer.import_project(self.app, self.empty)
        right = transfer.import_project(self.app, export(self.app, left["id"]))
        self.assertEqual((left["name"], right["dataset"]), ("空项目", None))
        self.assertNotEqual(left["id"], right["id"])
        self.assertEqual(self.s.list_objects(right["id"], "models"), [])
        p = transfer.import_project(self.app, self.baseline)
        self.assertEqual(p["dataset"], "yingmai")
        baseline = {a["sha256"]: a for a in self.s.list_objects("yingmai", "assets")}
        clone = self.s.list_objects(p["id"], "assets")
        self.assertCountEqual([a["sha256"] for a in clone], baseline)
        for a in clone:
            original = baseline[a["sha256"]]
            self.assertNotEqual(a["id"], original["id"])
            self.assertEqual(self.s.asset_path(a), self.s.asset_path(original))
        for suffix in ("-static", "-synthetic"):
            gate = self.s.gate(p["id"] + suffix)
            self.assertEqual(
                gate, {**self.s.gate("yingmai" + suffix), "model_id": p["id"] + suffix}
            )

    def test_history_upload_published_files_and_second_generation(self):
        old = self.source.worker.get(self.jid)
        result_bytes = {
            a["role"]: self.source.worker.artifact(a["id"])[1].read_bytes()
            for a in self.source.worker.artifacts(jid=self.jid)
        }
        package = self.full
        for _ in range(2):
            with mock.patch.object(
                self.app.worker, "submit", side_effect=AssertionError("scheduled")
            ):
                p = transfer.import_project(self.app, package)
            pid = p["id"]
            self.assertEqual(p["status"], "archived")
            objs = {
                r["name"]: r
                for cat in (
                    "scopes",
                    "models",
                    "assets",
                    "configs",
                    "scenarios",
                    "decisions",
                )
                for r in self.s.list_objects(pid, cat)
            }
            a = objs["轨迹.csv"]
            self.assertEqual(a["source_ref"], "blobs/" + pid + "/" + sha(self.csv))
            self.assertEqual(self.s.asset_path(a).read_bytes(), self.csv)
            self.assertEqual(a["qc"]["rows"], 2)
            self.assertEqual(objs["子域"]["mask_asset_id"], a["id"])
            self.assertEqual(objs["子域"]["parent_id"], pid + "-domain")
            self.assertEqual(objs["派生模型"]["parent_id"], pid + "-static")
            cfg = objs["原配置"]
            self.assertEqual(
                (cfg["model_id"], cfg["scope_id"], cfg["scenario_id"]),
                (objs["派生模型"]["id"], objs["子域"]["id"], objs["工况"]["id"]),
            )
            self.assertEqual(
                cfg["parameters"], {"thresholds": [0, 0.125], "asset_ids": [a["id"]]}
            )
            self.assertEqual(objs["配置二"]["parent_id"], cfg["id"])
            self.assertEqual(objs["审定"]["config_id"], cfg["id"])
            (job,) = self.app.worker.jobs(pid)
            job = self.app.worker.get(job["id"])
            self.assertEqual(
                (job["status"], job["pid"], job["created_at"]),
                ("succeeded", None, old["created_at"]),
            )
            req = job["request"]
            self.assertEqual(
                (
                    req["project_id"],
                    req["model_version_id"],
                    req["job_id"],
                    req["scenario_id"],
                ),
                (pid, pid + "-static", job["id"], objs["工况"]["id"]),
            )
            self.assertEqual(job["request_hash"], sha(dumps(req).encode()))
            run = self.s.base / "runs" / job["id"]
            self.assertEqual(json.loads((run / "request.json").read_bytes()), req)
            self.assertEqual(
                (run / "worker.log").read_bytes(),
                (self.source.s.base / "runs" / self.jid / "worker.log").read_bytes(),
            )
            manifest = self.app.dispatch("GET", f"/jobs/{job['id']}/manifest", {}, {})
            self.assertEqual(
                (manifest["job_id"], manifest["model_version_id"]),
                (job["id"], pid + "-static"),
            )
            (derived,) = [r for r in objs.values() if "source_job_id" in r]
            self.assertEqual(
                (
                    derived["source_job_id"],
                    derived["parent_id"],
                    derived["artifact_manifest"],
                ),
                (job["id"], pid + "-static", f"/api/v1/jobs/{job['id']}/manifest"),
            )
            self.assertFalse(self.s.gate(derived["id"])["field_ready"])
            arts = self.app.worker.artifacts(pid=pid)
            self.assertCountEqual([a["source_role"] for a in arts], result_bytes)
            self.assertEqual(
                objs["显示配置"]["parameters"]["run"],
                next(a["id"] for a in arts if a["source_role"] == self.selected_role),
            )
            for art in arts:
                raw = self.app.worker.artifact(art["id"])[1].read_bytes()
                self.assertIs(art["download_only"], True)
                self.assertEqual(art["role"], "download." + art["source_role"])
                self.assertEqual(raw, result_bytes[art["source_role"]])
                self.assertEqual(
                    (art["job_id"], art["project_id"], art["sha256"]),
                    (job["id"], pid, sha(raw)),
                )
            package = export(self.app, pid)

    def test_imported_results_reach_only_the_download_path(self):
        import numpy as np
        from server import result_view

        pid = transfer.import_project(self.app, self.full)["id"]
        (job,) = self.app.worker.jobs(pid)
        with mock.patch.object(
            np, "load", side_effect=AssertionError("opened array")
        ), mock.patch.object(
            result_view, "typed_csv", side_effect=AssertionError("parsed result CSV")
        ):
            view = result_view.result_view(self.app, job["id"], {})
        self.assertEqual(view["kind"], "metrics")
        for a in self.app.worker.artifacts(pid=pid):
            file = self.app.dispatch(
                "GET", "/artifacts/" + a["id"] + "/download", {}, {}
            )
            self.assertEqual(sha(file.path.read_bytes()), a["sha256"])

    def test_archive_shape_paths_links_and_duplicates(self):
        items = list(members(self.empty).items())
        for name in (
            "../outside.csv",
            "/outside.json",
            "C:/outside",
            "runs\\x\\data",
            "assets/x:ads",
            "assets/CON.csv",
            "assets/file.",
            "sub/",
            "r/" * 6 + "a",
            "registry.JSON",
            "extra.json",
            "registry.json",
        ):
            with self.subTest(name=name), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                self.reject(pack(items + [(name, b"x")]))
        self.reject(pack({**dict(items), "report.md": b"# unrelated notes"}.items()))
        link = zipfile.ZipInfo("registry.json")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.reject(pack([(link if n == "registry.json" else n, b) for n, b in items]))
        for raw in (
            b"",
            b"not a project",
            self.empty[:-4],
            self.empty + b"extra",
            pack(items[1:]),
            pack([("other.json", b"{}")]),
        ):
            with self.subTest(size=len(raw)):
                self.reject(raw)

    def test_reader_budgets_and_strict_json(self):
        entries = members(self.empty)
        for limit in (
            "MAX_ZIP_BYTES",
            "MAX_TOTAL_BYTES",
            "MAX_FILE_BYTES",
            "MAX_MEMBERS",
            "MAX_JSON_BYTES",
        ):
            with self.subTest(limit=limit), mock.patch.object(transfer, limit, 2):
                self.reject(self.empty, 413)
        for invalid in (
            b'{"id":"a","id":"b"}',
            b"NaN",
            b"[1e9999]",
            b"\xff",
            b"[" * 100 + b"]" * 100,
        ):
            self.reject(pack({**entries, "project.json": invalid}.items()))
        bad = bytearray(self.empty)
        name_size, extra_size = struct.unpack_from("<HH", bad, 26)
        bad[30 + name_size + extra_size] ^= 0x11
        self.reject(bytes(bad))

    def test_reject_inconsistent_registry_and_gate(self):
        base = members(self.baseline)
        for name, fn in (
            ("registry.json", lambda d: d["assets"][0].update(sha256="1" * 64)),
            ("registry.json", lambda d: d["assets"].pop()),
            ("registry.json", lambda d: d["assets"][0].update(role="trajectory")),
            ("registry.json", lambda d: d["models"][0].update(project_id="other")),
            (
                "registry.json",
                lambda d: d["models"][0].update(parent_id=d["models"][0]["id"]),
            ),
            ("registry.json", lambda d: d["models"][0].update(id=d["scopes"][0]["id"])),
            ("registry.json", lambda d: d["models"][0].update(stage="physical_ready")),
            ("registry.json", lambda d: d.update(future_objects=[])),
            ("gate.json", lambda d: d[0].update(field_ready=True)),
            ("gate.json", lambda d: d.pop()),
        ):
            with self.subTest(name=name, edit=fn.__code__.co_firstlineno):
                self.reject(pack(change(base, name, fn).items()))

    def test_workspace_asset_qc_size_bytes_and_untrusted_locations(self):
        base = members(self.full)
        key = next(k for k in base if k.startswith("assets/"))

        def upload(registry):
            return next(a for a in registry["assets"] if a["storage"] == "workspace")

        for fn in (
            lambda r: upload(r).update(size_bytes=1),
            lambda r: upload(r).update(unit="ft"),
            lambda r: upload(r)["qc"].update(rows=True),
        ):
            self.reject(pack(change(base, "registry.json", fn).items()))
        self.reject(
            pack({**base, key: self.csv.replace(b"2,3,4,5", b"2,3,4,6")}.items())
        )
        self.reject(pack([(k, v) for k, v in base.items() if k != key]))
        safe = change(
            base,
            "registry.json",
            lambda r: [a.update(source_ref="../../untrusted") for a in r["assets"]],
        )
        pid = transfer.import_project(self.app, pack(safe.items()))["id"]
        self.assertTrue(
            all(
                "untrusted" not in a["source_ref"]
                for a in self.s.list_objects(pid, "assets")
            )
        )

    def test_job_relationships_manifests_inputs_and_artifacts(self):
        base = members(self.full)
        run = "runs/" + self.jid + "/"
        manifest = run + "published/result_manifest.json"
        for name, fn in (
            ("jobs.json", lambda d: d[0].update(status="queued")),
            ("jobs.json", lambda d: d[0].update(request_hash="1" * 64)),
            ("jobs.json", lambda d: d[0].update(parent_job_id=self.jid)),
            (run + "request.json", lambda d: d.update(config={"other": 1})),
            (manifest, lambda d: d.update(job_id="foreign")),
            (manifest, lambda d: d["artifacts"].pop()),
            (manifest, lambda d: d["artifacts"][0].update(sha256="1" * 64)),
            ("artifacts.json", lambda d: d[0].update(path="../another")),
            ("artifacts.json", lambda d: d[0].update(model_id="yingmai-static")),
            ("artifacts.json", lambda d: d[0].update(metadata="{}")),
            ("registry.json", lambda d: d["configs"][0].update(scope_id="foreign")),
        ):
            with self.subTest(name=name, edit=fn.__code__.co_firstlineno):
                self.reject(pack(change(base, name, fn).items()))
        jobs = json.loads(base["jobs.json"])
        req = jobs[0]["request"]
        req["inputs"][0]["sha256"] = "8" * 64
        jobs[0]["request_hash"] = sha(dumps(req).encode())
        self.reject(
            pack(
                {
                    **base,
                    "jobs.json": dumps(jobs),
                    run + "request.json": dumps(req),
                }.items()
            )
        )
        result = run + "published/labels.npy"
        self.reject(pack({**base, result: bytes(len(base[result]))}.items()))
        self.reject(pack([(k, v) for k, v in base.items() if k != manifest]))

    def test_consistent_but_unsupported_result_and_changed_provenance(self):
        def replace_art(role, *, rename=None, transform=None):
            data = members(self.full)
            manifest_key = "runs/" + self.jid + "/published/result_manifest.json"
            manifest = json.loads(data[manifest_key])
            descriptor = next(a for a in manifest["artifacts"] if a["role"] == role)
            old = descriptor["relative_path"]
            prefix = "runs/" + self.jid + "/published/"
            raw = data.pop(prefix + old)
            if transform:
                raw = transform(raw)
            new = rename or old
            descriptor.update(relative_path=new, sha256=sha(raw), size_bytes=len(raw))
            rows = json.loads(data["artifacts.json"])
            row = next(a for a in rows if a["role"] == role)
            row.update(**descriptor, path=new, metadata=dumps(descriptor))
            data.update(
                {
                    manifest_key: dumps(manifest),
                    "artifacts.json": dumps(rows),
                    prefix + new: raw,
                }
            )
            return pack(data.items())

        self.reject(replace_art("labels", rename="unregistered.txt"))
        self.reject(
            replace_art(
                "provenance",
                transform=lambda raw: dumps(
                    {**json.loads(raw), "request_sha256": "0" * 64}
                ).encode(),
            )
        )
        self.reject(
            replace_art(
                "provenance",
                transform=lambda raw: dumps(
                    {**json.loads(raw), "field_gate": {}}
                ).encode(),
            )
        )
        with mock.patch.object(transfer, "digest", return_value="0" * 64):
            self.reject(self.baseline)

    def test_concurrent_imports_keep_distinct_ids_and_blob_directories(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            projects = list(
                pool.map(
                    lambda _: transfer.import_project(self.app, self.full), range(2)
                )
            )
        self.assertNotEqual(projects[0]["id"], projects[1]["id"])
        ids = []
        for p in projects:
            pid = p["id"]
            (aid,) = [
                a
                for a in self.s.list_objects(pid, "assets")
                if a["storage"] == "workspace"
            ]
            (job,) = self.app.worker.jobs(pid)
            ids.append(
                {
                    pid,
                    aid["id"],
                    job["id"],
                    *(a["id"] for a in self.app.worker.artifacts(pid=pid)),
                }
            )
            self.assertEqual(self.s.asset_path(aid).read_bytes(), self.csv)
        self.assertTrue(ids[0].isdisjoint(ids[1]))

    def test_field_project_nested_input_pins_and_version_ancestry(self):
        pid = self.s.new_project({"name": "现场待审"})["id"]
        first = self.s.add_object(
            pid, "models", {"name": "原始模型", "data_kind": "field"}
        )
        next_model = self.s.add_object(
            pid, "models", {"name": "候选二", "parent_id": first["id"]}
        )
        a = self.s.add_asset(
            pid,
            {
                "name": "井.csv",
                "unit": "m",
                "role": "trajectory",
                "content": self.csv.decode(),
            },
        )
        pin = {
            "asset_id": a["id"],
            "sha256": a["sha256"],
            "role": a["role"],
            "size_bytes": len(self.csv),
        }
        self.s.add_object(
            pid,
            "configs",
            {
                "name": "固定输入",
                "model_version_id": next_model["id"],
                "parameters": {"inputs": [pin]},
            },
        )
        package = export(self.app, pid)
        clone = transfer.import_project(self.app, package)["id"]
        (cfg,) = self.s.list_objects(clone, "configs")
        (cloned_asset,) = self.s.list_objects(clone, "assets")
        self.assertEqual(
            cfg["parameters"]["inputs"], [{**pin, "asset_id": cloned_asset["id"]}]
        )
        child = self.s.obj(cfg["model_version_id"], "models", clone)
        self.assertEqual(
            (child["version"], self.s.obj(child["parent_id"], "models", clone)["name"]),
            (2, "原始模型"),
        )
        self.assertFalse(self.s.gate(child["id"])["field_ready"])
        self.assertIsNone(self.s.project(clone)["dataset"])

        def edit(reg):
            reg["configs"][0]["parameters"]["inputs"][0]["sha256"] = "8" * 64

        self.reject(pack(change(members(package), "registry.json", edit).items()))

    def test_terminal_retries_have_fresh_parents_and_stay_finished(self):
        pid = self.s.new_project({"name": "取消记录", "import_from": "yingmai"})["id"]
        w = self.app.worker
        with w.lock:
            first = w.submit(
                {
                    "project_id": pid,
                    "operation": "build_network",
                    "engine_id": "yingmai.static24",
                }
            )
            w.cancel(first["id"])
            retry = w.retry(first["id"])
            w.cancel(retry["id"])
        clone = transfer.import_project(self.app, export(self.app, pid))["id"]
        a, b = sorted(w.jobs(clone), key=lambda j: j["attempt"])
        self.assertEqual(
            (a["status"], b["status"], a["parent_job_id"], b["parent_job_id"]),
            ("cancelled", "cancelled", None, a["id"]),
        )
        self.assertNotIn(a["id"], (first["id"], retry["id"]))
        self.assertEqual(w.artifacts(pid=clone), [])

    def test_commit_failure_removes_published_directories(self):
        before = self.snapshot()
        original = self.s.db

        @contextlib.contextmanager
        def fail_commit():
            with original() as c:
                yield c
                if c.in_transaction:
                    self.assertTrue(any((self.s.base / "runs").iterdir()))
                    with original() as reader:
                        self.assertEqual(
                            reader.execute("SELECT count(*) FROM projects").fetchone()[
                                0
                            ],
                            1,
                        )
                    raise sqlite3.OperationalError("injected commit failure")

        with mock.patch.object(self.s, "db", fail_commit), self.assertRaises(
            sqlite3.OperationalError
        ):
            transfer.import_project(self.app, self.full)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
