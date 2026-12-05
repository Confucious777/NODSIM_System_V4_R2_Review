"""V2 workflow contract, process lifecycle and integrity regressions."""

import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from server.store import Fault, Store, dumps, sha
from server.workflow_v2_contract import engine as stage_engine
from server.workflows_v2 import WorkflowsV2

ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        self.project = self.store.new_project({"name": "Workflow tests"})["id"]
        self.asset = self.store.add_asset(
            self.project,
            {
                "name": "trajectory.csv",
                "role": "trajectory",
                "unit": "m",
                "content": "well,md,x,y,z\nA,0,1,2,3\nA,2,2,3,4\n",
            },
        )
        self.service = WorkflowsV2(self.store)
        self.addCleanup(self.service.close)

    def call(self, method, path="/workflows", data=None, **query):
        return self.service.dispatch(
            method, path, query, data if data is not None else {}
        )

    def stage(self, stage_id="qc", operation="inspect_data", **fields):
        engine = stage_engine(operation)
        return {
            "stage_id": stage_id,
            "operation": operation,
            "engine_id": engine,
            "engine_version": "2.0.0",
            "data_kind": "field",
            "depends_on": [],
            "inputs": [self.source()] if operation == "inspect_data" else [],
            "config": {},
            "expected_roles": ["qc_report"],
            **fields,
        }

    def source(self, **fields):
        return {
            "role": self.asset["role"],
            "asset_id": self.asset["id"],
            "sha256": self.asset["sha256"],
            **fields,
        }

    def request(self, *stages, workflow_id="experiment-1"):
        return {
            "schema_version": "2.0-workflow",
            "project_id": self.project,
            "workflow_id": workflow_id,
            "stages": list(stages) or [self.stage()],
        }

    def wait_for(self, *states):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            value = self.call("GET", "/workflows/experiment-1", project_id=self.project)
            if value["state"] in states:
                return value
            time.sleep(0.025)
        self.fail(f"Expected {states}, got {value}")

    def fault(self, status, code, method, path="/workflows", data=None, **query):
        with self.assertRaises(Fault) as ctx:
            self.call(method, path, data, **query)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (status, code))

    def test_templates_match_schema_and_job_registry_is_isolated(self):
        from jsonschema import Draft202012Validator

        schema_path = next((ROOT / "handoff_v2").glob("*/workflow_request.schema.json"))
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        templates = self.call("GET", "/workflows/templates")
        self.assertEqual(templates, self.call("GET", "/workflows/templates"))
        self.assertEqual(len(templates["templates"]), 9)
        self.assertEqual(
            [x["engine_id"] for x in templates["templates"] if x["runnable"]],
            ["platform.asset_qc"],
        )
        qc = dict(
            templates["templates"][0]["stage"],
            inputs=[self.source()],
            data_kind="field",
        )
        request = self.request(qc)
        Draft202012Validator(schema).validate(request)
        self.call("POST", data=request)
        self.wait_for("succeeded")
        with self.store.db() as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertIsNone(self.call("GET", "/jobs"))
        self.fault(405, "METHOD", "POST", "/workflows/templates")

    def test_qc_provenance_and_reserved_dependency_branch(self):
        science = self.stage(
            "science",
            "simulate",
            depends_on=["qc"],
            inputs=[
                {"role": "source_qc", "from_stage": "qc", "output_role": "qc_report"}
            ],
            expected_roles=["simulation_run"],
        )
        child = self.stage(
            "fit",
            "history_match",
            depends_on=["science"],
            inputs=[
                {
                    "role": "prior",
                    "from_stage": "science",
                    "output_role": "simulation_run",
                }
            ],
        )
        request = self.request(child, science, self.stage())
        self.assertEqual(self.call("POST", data=request)["state"], "queued")
        done = self.wait_for("blocked")
        stages = {v["stage_id"]: v for v in done["stages"]}
        self.assertEqual(stages["qc"]["state"], "succeeded")
        self.assertEqual(stages["science"]["error"]["code"], "ENGINE_RESERVED")
        self.assertEqual(stages["fit"]["error"]["code"], "DEPENDENCY_BLOCKED")
        self.assertEqual(stages["science"]["outputs"], [])
        self.assertEqual(stages["fit"]["outputs"], [])
        export = self.call(
            "GET", "/workflows/experiment-1/export", project_id=self.project
        )
        self.assertEqual(export["workflow"]["request"], request)
        self.assertEqual(len(export["results"]), 1)
        results = self.call(
            "GET", "/workflows/experiment-1/results", project_id=self.project
        )["items"]
        self.assertEqual(
            [(x["stage_id"], x["role"]) for x in results], [("qc", "qc_report")]
        )
        raw, mime = self.call(
            "GET",
            results[0]["download_url"].removeprefix("/api/v1"),
            project_id=self.project,
        )
        self.assertEqual(sha(raw), results[0]["sha256"])
        self.assertEqual(mime, "application/json; charset=utf-8")
        result = export["results"][0]
        self.assertEqual(
            sha(dumps(result["content"]).encode("utf-8")), result["sha256"]
        )
        self.assertEqual(result["content"]["sources"][0]["qc"]["rows"], 2)
        self.assertEqual(
            result["content"]["sources"][0]["sha256"], self.asset["sha256"]
        )
        events = export["events"]
        self.assertEqual(
            [x["state"] for x in events if x["stage_id"] == "qc"],
            ["queued", "running", "succeeded"],
        )
        part = self.call(
            "GET", "/workflows/experiment-1/events", after_seq=events[0]["seq"], limit=2
        )
        self.assertEqual(part["items"], events[1:3])
        self.assertTrue(part["has_more"])
        self.fault(409, "WORKFLOW_EXISTS", "POST", data=request)
        self.fault(409, "NO_RETRY", "POST", "/workflows/experiment-1/resume")

    def test_validation_rejects_bad_graph_and_unregistered_contracts(self):
        for stages, code in [
            (
                [self.stage("a", depends_on=["b"]), self.stage("b", depends_on=["a"])],
                "DAG_CYCLE",
            ),
            ([self.stage("a", depends_on=["b"])], "DEPENDENCY"),
            ([self.stage("a"), self.stage("a")], "STAGE_ID"),
            ([self.stage("a", engine_id="arbitrary.engine")], "ENGINE"),
            ([self.stage("a", engine_version="2.1.0")], "ENGINE"),
            ([self.stage("a", expected_roles=["invented"])], "ROLE"),
            (
                [
                    self.stage("a"),
                    self.stage(
                        "b",
                        "simulate",
                        depends_on=["a"],
                        data_kind="synthetic",
                        inputs=[
                            {
                                "role": "check",
                                "from_stage": "a",
                                "output_role": "qc_report",
                            }
                        ],
                    ),
                ],
                "DATA_KIND",
            ),
            (
                [
                    self.stage("a"),
                    self.stage(
                        "b",
                        "simulate",
                        inputs=[
                            {
                                "role": "check",
                                "from_stage": "a",
                                "output_role": "qc_report",
                            }
                        ],
                    ),
                ],
                "DEPENDENCY",
            ),
            (
                [
                    self.stage("a"),
                    self.stage(
                        "b",
                        "simulate",
                        depends_on=["a"],
                        inputs=[
                            {"role": "check", "from_stage": "a", "output_role": "fake"}
                        ],
                    ),
                ],
                "ROLE",
            ),
        ]:
            with self.subTest(code=code):
                self.fault(422, code, "POST", data=self.request(*stages))
        self.fault(
            422, "WORKFLOW_ID", "POST", data=self.request(workflow_id="../escape")
        )
        self.assertEqual(self.call("GET", project_id=self.project)["items"], [])

    def test_handoff_binary_and_project_export(self):
        asset = next(
            a
            for a in self.store.list_objects("yingmai", "assets")
            if a["role"] == "roi24"
        )
        stage = self.stage(
            data_kind="real_index",
            inputs=[
                {
                    "role": asset["role"],
                    "asset_id": asset["id"],
                    "sha256": asset["sha256"],
                }
            ],
            config={"model_id": "yingmai-static", "scope_id": "yingmai-domain"},
        )
        self.project = "yingmai"
        self.call("POST", data=self.request(stage))
        self.wait_for("succeeded")
        snapshot = self.service.project_export(self.project)
        self.assertEqual(len(snapshot["items"]), 1)
        exported = snapshot["exports"][0]
        self.assertEqual(
            exported,
            self.call("GET", "/workflows/experiment-1/export", project_id=self.project),
        )
        report = exported["results"][0]["content"]
        self.assertEqual(
            report["sources"][0]["qc"]["validation"], "registered_manifest_sha256"
        )
        self.assertEqual(report["sources"][0]["sha256"], asset["sha256"])
        self.assertEqual(report["catalog"]["scope"]["id"], "yingmai-domain")

    def test_single_scheduler_owner_per_workspace(self):
        with self.assertRaises(Fault) as ctx:
            WorkflowsV2(self.store)
        self.assertEqual(ctx.exception.code, "WORKFLOW_OWNER")
        self.service.close()
        self.service = WorkflowsV2(self.store)
        self.addCleanup(self.service.close)
        self.call("POST", data=self.request())
        self.wait_for("succeeded")

    def test_retry_rejects_changed_catalog_snapshot(self):
        path = self.store.asset_path(self.asset)
        path.unlink()
        self.call("POST", data=self.request())
        failed = self.wait_for("failed")["stages"][0]
        self.assertEqual(failed["error"]["code"], "ASSET_UNAVAILABLE")
        with self.store.db() as c:
            c.execute(
                "UPDATE objects SET name='different.csv' WHERE id=?",
                (self.asset["id"],),
            )
        self.fault(409, "SNAPSHOT_CHANGED", "POST", "/workflows/experiment-1/resume")
        self.assertEqual(
            self.wait_for("failed")["stages"][0]["job_id"], failed["job_id"]
        )

    def test_project_scope_model_source_and_path_validation(self):
        other = self.store.new_project({"name": "Other"})["id"]
        scope = self.store.add_object(
            self.project, "scopes", {"name": "Field", "data_kind": "field"}
        )
        model = self.store.add_object(
            self.project,
            "models",
            {"name": "Field model", "scope_id": scope["id"], "data_kind": "field"},
        )
        wrong_scope = self.store.add_object(
            self.project, "scopes", {"name": "Wrong", "data_kind": "field"}
        )
        self.fault(
            404, "REFERENCE", "POST", data={**self.request(), "project_id": other}
        )
        self.fault(
            422,
            "ROLE",
            "POST",
            data=self.request(self.stage(inputs=[self.source(role="pvt")])),
        )
        self.fault(
            409,
            "ASSET_HASH",
            "POST",
            data=self.request(self.stage(inputs=[self.source(sha256="0" * 64)])),
        )
        self.fault(
            404,
            "REFERENCE",
            "POST",
            data=self.request(self.stage(config={"model_id": "yingmai-static"})),
        )
        self.fault(
            422,
            "CONFIG",
            "POST",
            data=self.request(self.stage(config={"path": "C:/raw.csv"})),
        )
        self.fault(
            422,
            "SCOPE",
            "POST",
            data=self.request(
                self.stage(
                    config={"model_id": model["id"], "scope_id": wrong_scope["id"]}
                )
            ),
        )
        tampered = {**self.asset, "source_ref": f"blobs/{other}/{self.asset['sha256']}"}
        with self.store.db() as c:
            original = c.execute(
                "SELECT body FROM objects WHERE id=?", (self.asset["id"],)
            ).fetchone()[0]
            c.execute(
                "UPDATE objects SET body=? WHERE id=?",
                (dumps(tampered), self.asset["id"]),
            )
        self.fault(422, "ASSET_PATH", "POST", data=self.request())
        with self.store.db() as c:
            c.execute(
                "UPDATE objects SET body=? WHERE id=?", (original, self.asset["id"])
            )
        self.call(
            "POST",
            data=self.request(
                self.stage(config={"model_id": model["id"], "model_version": 1})
            ),
        )
        self.wait_for("succeeded")
        self.fault(404, "WORKFLOW", "GET", "/workflows/experiment-1", project_id=other)
        self.assertEqual(self.call("GET", project_id=other)["items"], [])
        self.store.update_project(self.project, {"status": "archived"})
        self.fault(409, "ARCHIVED", "POST", data=self.request(workflow_id="another"))

    def test_changed_source_fails_after_queue_and_retry_creates_new_attempt(self):
        source = self.store.asset_path(self.asset)
        raw = source.read_bytes()
        source.write_bytes(raw.replace(b"A,2", b"A,3"))
        dependent = self.stage(
            "check_again",
            depends_on=["qc"],
            inputs=[
                self.source(),
                {"role": "upstream", "from_stage": "qc", "output_role": "qc_report"},
            ],
        )
        original = self.request(self.stage(), dependent)
        self.call("POST", data=copy.deepcopy(original))
        failed = self.wait_for("failed")
        self.assertEqual([x["state"] for x in failed["stages"]], ["failed", "blocked"])
        self.assertEqual(failed["stages"][0]["error"]["code"], "ASSET_HASH")
        self.assertEqual(failed["stages"][0]["outputs"], [])
        source.write_bytes(raw)
        self.fault(
            422, "ACTION_BODY", "POST", "/workflows/experiment-1/resume", {"stages": []}
        )
        resumed = self.call("POST", "/workflows/experiment-1/resume")
        self.assertEqual(resumed["request"], original)
        done = self.wait_for("succeeded")
        for old, new in zip(failed["stages"], done["stages"]):
            self.assertNotEqual(new["job_id"], old["job_id"])
            self.assertEqual(new["parent_job_id"], old["job_id"])
            self.assertEqual(new["attempt"], 2)
            self.assertEqual(new["input_hash"], old["input_hash"])
            self.assertEqual(new["attempts"][0]["state"], old["state"])
        with self.store.db() as c:
            rel = c.execute(
                "SELECT path FROM workflow_v2_results WHERE job_id=?",
                (done["stages"][0]["job_id"],),
            ).fetchone()[0]
        (self.store.base / rel).write_bytes(b"corrupt")
        self.fault(409, "RESULT_INTEGRITY", "GET", "/workflows/experiment-1/export")

    def test_hard_exit_between_file_publication_and_database_commit(self):
        import subprocess
        import sys

        self.service.close()
        code = """
import json
import os
import sys
import threading
from server.store import Store
from server.workflows_v2 import WorkflowsV2

class CrashDuringCommit(WorkflowsV2):
    def _publish(self, conn, job, report):
        super()._publish(conn, job, report)
        os._exit(91)

service = CrashDuringCommit(Store(sys.argv[1]))
service.dispatch("POST", "/workflows", {}, json.load(sys.stdin))
threading.Event().wait(20)
"""
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code, self.temp.name],
            input=dumps(self.request()).encode("utf-8"),
            capture_output=True,
            cwd=ROOT,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 91, proc.stderr.decode("utf-8", "replace"))
        running = self.wait_for("running")["stages"][0]
        orphan = self.store.base / "workflow-v2-results" / (running["job_id"] + ".json")
        self.assertTrue(orphan.exists())
        self.assertEqual(running["outputs"], [])
        self.service = WorkflowsV2(self.store)
        self.addCleanup(self.service.close)
        restored = self.wait_for("interrupted")["stages"][0]
        self.assertEqual(restored["error"]["code"], "RESTART_INTERRUPTED")
        self.assertFalse(orphan.exists())
        self.call("POST", "/workflows/experiment-1/resume")
        retry = self.wait_for("succeeded")["stages"][0]
        self.assertEqual(retry["parent_job_id"], running["job_id"])
        self.assertEqual(len(retry["outputs"]), 1)

    def test_actual_process_cancellation_and_graceful_restart(self):
        from server import workflows_v2 as module
        import subprocess
        import sys

        real_popen = subprocess.Popen
        started = threading.Event()
        child = []

        def hold_process(args, **kwargs):
            proc = real_popen(
                [sys.executable, "-B", "-c", "import time; time.sleep(60)"], **kwargs
            )
            child.append(proc)
            started.set()
            return proc

        second = self.stage("next", depends_on=["qc"])
        with patch.object(module.subprocess, "Popen", side_effect=hold_process):
            self.call("POST", data=self.request(self.stage(), second))
            self.assertTrue(started.wait(5))
            self.wait_for("running")
            self.assertEqual(
                self.call("POST", "/workflows/experiment-1/cancel")["state"],
                "cancelling",
            )
            cancelled = self.wait_for("cancelled")
            self.assertIsNotNone(child[0].poll())
            self.assertEqual(
                [x["state"] for x in cancelled["stages"]], ["cancelled", "blocked"]
            )
            started.clear()
            self.call("POST", "/workflows/experiment-1/resume")
            self.assertTrue(started.wait(5))
            self.service.close()
            self.assertIsNotNone(child[1].poll())
        self.service = WorkflowsV2(self.store)
        self.addCleanup(self.service.close)
        recovered = self.wait_for("interrupted")
        self.assertEqual(recovered["stages"][0]["error"]["code"], "SERVICE_STOPPED")
        self.assertEqual(recovered["stages"][0]["outputs"], [])
        self.call("POST", "/workflows/experiment-1/resume")
        self.assertEqual(self.wait_for("succeeded")["stages"][0]["attempt"], 3)


if __name__ == "__main__":
    unittest.main()
