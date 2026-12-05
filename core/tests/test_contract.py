"""Run from the system root: python -m unittest discover -s core/tests -v."""

import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

import numpy as np
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent
FIX = ROOT / "handoff/08_历史规范/fixtures"
SCHEMAS = ROOT / "handoff/02_接口"
OPS = {
    "yingmai.full_graph": ("graph_inspect", "real_index"),
    "yingmai.static24": ("build_network", "real_index"),
    "yingmai.static3d": ("build_network", "real_index"),
    "yingmai.roi_single_phase": ("simulate", "real_index"),
    "yingmai.roi_schur": ("reduce_network", "real_index"),
    "synthetic.threephase_wells": ("simulate", "synthetic"),
    "synthetic.esmda": ("history_match", "synthetic"),
}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def call(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "core.cli", *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=900,
    )


def request(engine, config=None, **changes):
    op, kind = OPS[engine]
    return dict(
        {
            "schema_version": "1.0",
            "job_id": "job-test",
            "project_id": "test-project",
            "model_version_id": "yingmai-synthetic" if kind == "synthetic" else "yingmai-static",
            "operation": op,
            "engine_id": engine,
            "engine_version": "1.0.0",
            "data_kind": kind,
            "inputs": [],
            "config": config or {},
        },
        **changes,
    )


class ContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def job(self, req, expected=0, suffix="out"):
        Draft202012Validator(load_json(SCHEMAS / "job_request.schema.json")).validate(req)
        reqfile = self.tmp / "request.json"
        reqfile.write_text(json.dumps(req), encoding="utf-8")
        out = self.tmp / suffix
        proc = call("run", "--request", reqfile, "--out", out)
        self.assertEqual(proc.returncode, expected, (proc.stdout, proc.stderr))
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        manifest = load_json(out / "result_manifest.json")
        Draft202012Validator(load_json(SCHEMAS / "result_manifest.schema.json")).validate(manifest)
        self.assertEqual(req["model_version_id"], manifest["model_version_id"])
        self.assertEqual(req["operation"], manifest["operation"])
        files = {}
        for item in manifest["artifacts"]:
            target = (out / item["relative_path"]).resolve()
            self.assertTrue(target.is_relative_to(out))
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), item["sha256"])
            self.assertEqual(target.stat().st_size, item["size_bytes"])
            self.assertEqual(item["data_kind"], req["data_kind"])
            files[item["role"]] = target
        if expected == 0:
            self.assertEqual(manifest["status"], "succeeded")
            self.assertTrue(load_json(files["provenance"])["inputs"])
        else:
            self.assertNotEqual(manifest["status"], "succeeded")
            self.assertTrue(manifest["error"]["code"])
            self.assertFalse(files)
        return manifest, files

    def test_registry(self):
        proc = call("capabilities", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        records = json.loads(proc.stdout)
        for engine, (op, kind) in OPS.items():
            (cap,) = [c for c in records if c["engine_id"] == engine]
            self.assertEqual(
                (cap["operation"], cap["version"], cap["availability"]),
                (op, "1.0.0", "runnable_verified"),
            )
            self.assertEqual(cap["supported_data_kinds"], [kind])
            self.assertTrue(cap["inputs"])
            Draft202012Validator.check_schema(cap["parameter_schema"])
        for cap in records:
            self.assertEqual(
                "runnable_verified" == cap["availability"] and "field" in cap["supported_data_kinds"],
                False,
            )

    def test_full_graph(self):
        manifest, files = self.job(request("yingmai.full_graph"))
        ref = load_json(ROOT / "handoff/04_参考程序/verification_sources.json")
        metrics = manifest["metrics"]
        for k, v in ref["full_graph"].items():
            self.assertEqual(metrics[k], v, k)
        self.assertEqual(
            load_json(files["topology_metrics"])["roi_checks"], ref["real_roi_label_checks"]
        )
        with np.load(files["topology_membership"]) as d:
            self.assertEqual(len(d["node_id"]), 355572)
            self.assertEqual(len(d["isolated_node_ids"]), 146195)

    def test_real_static24(self):
        manifest, files = self.job(request("yingmai.static24"))
        for key, value in load_json(FIX / "expected_summary.json").items():
            self.assertEqual(manifest["metrics"][key], value, key)
        np.testing.assert_array_equal(np.load(files["labels"]), np.load(FIX / "expected_labels.npy"))
        for key in ("nodes", "edges"):
            with (
                files[key].open(encoding="utf-8-sig") as result,
                (FIX / f"expected_{key}.csv").open(encoding="utf-8-sig") as baseline,
            ):
                rows = list(csv.DictReader(result))
                truth = list(csv.DictReader(baseline))
                self.assertEqual(len(rows), len(truth))
                for a, b in zip(rows, truth):
                    for field in b:
                        self.assertEqual(a[field], b[field], field)

    def test_existing_static3d(self):
        for size in (8, 16):
            manifest, files = self.job(
                request("yingmai.static3d", {"roi": "fault_track", "block": size}), suffix=str(size)
            )
            member = "04_candidates/fault_track__" + ("baseline" if size == 8 else "block16") + "/"
            legacy = next((ROOT / "handoff/07_原始交接资料").glob("Seismic*.zip"))
            with zipfile.ZipFile(legacy) as z:
                np.testing.assert_array_equal(
                    np.load(files["labels"]), np.load(io.BytesIO(z.read(member + "labels.npy")))
                )
                with (
                    np.load(files["edges"]) as output,
                    np.load(io.BytesIO(z.read(member + "edges.npz"))) as expected,
                ):
                    for kind in ("flow", "exchange"):
                        np.testing.assert_array_equal(output[kind], expected[kind])
                with (
                    np.load(files["nodes"]) as output,
                    np.load(io.BytesIO(z.read(member + "nodes.npz"))) as expected,
                ):
                    for k in ("node_type", "center_il_xl_k", "n_voxels", "attr_sum", "attr_count"):
                        np.testing.assert_allclose(output[k], expected[k], rtol=1e-12, atol=1e-10)
            self.assertEqual(manifest["metrics"]["block"], size)
            with np.load(files["interface_features"]) as side:
                self.assertEqual(side["raw_sum"].shape, (8, len(side["faces"]), 2))
                self.assertTrue(np.all(side["valid_count"] <= side["faces"].sum(1)[None, :, None]))

    def test_flow_and_schur(self):
        config = {"roi": "fault_track", "block": 16, "axis": "k", "mode": "transient"}
        _, files = self.job(request("yingmai.roi_single_phase", config))
        with (
            np.load(files["roi_state"]) as result,
            zipfile.ZipFile(next((ROOT / "handoff/07_原始交接资料").glob("*模型改进*.zip"))) as z,
        ):
            with np.load(
                io.BytesIO(z.read("results/fault_track_transient_压力与边通量.npz"))
            ) as expected:
                for key in (
                    "node_pressure_star",
                    "edge_flux_star",
                    "edge_endpoints",
                    "times",
                    "n_flow",
                ):
                    np.testing.assert_allclose(result[key], expected[key], rtol=1e-7, atol=1e-9)
        manifest, _ = self.job(
            request("yingmai.roi_schur", {"roi": "central", "block": 8}), suffix="schur"
        )
        m = manifest["metrics"]
        self.assertLess(m["max_field_difference"], 1e-6)
        self.assertGreater(m["reference_seconds"], 0)
        self.assertGreater(m["schur_seconds"], 0)

    def test_synthetic_wells(self):
        manifest, files = self.job(request("synthetic.threephase_wells"))
        with files["well_series"].open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r["active_mode"] for r in rows}, {"rate", "bhp_limit", "shut", "bhp"})
        self.assertTrue(all(not r["bhp_mpa"] for r in rows if r["active_mode"] == "shut"))
        self.assertLess(manifest["metrics"]["max_component_balance"], 1e-8)

    def test_synthetic_esmda(self):
        manifest, files = self.job(request("synthetic.esmda"))
        with zipfile.ZipFile(next((ROOT / "handoff/07_原始交接资料").glob("Seismic*.zip"))) as z:
            old = json.loads(z.read("06_solver_tests/synthetic_history_summary.json"))
        for key in (
            "ensemble_members",
            "holdout_rmse_before_mpa",
            "holdout_rmse_after_mpa",
            "posterior_multiplier",
        ):
            self.assertAlmostEqual(manifest["metrics"][key], old[key], places=7)
        with files["history_series"].open(encoding="utf-8-sig") as f:
            self.assertEqual([r["use"] for r in csv.DictReader(f)], ["history"] * 3 + ["holdout"] * 2)

    def test_gate_and_dispatch(self):
        for i, changes in enumerate(
            [
                {"data_kind": "field", "gate_manifest_asset_id": "field_ready"},
                {"engine_version": "other"},
                {"engine_id": "arbitrary"},
                {"operation": "optimize"},
                {"data_kind": "synthetic"},
            ]
        ):
            self.job(request("yingmai.static24", **changes), expected=3, suffix=str(i))
        for i, config in enumerate(
            [{"roi": "../../outside"}, {"block": 5}, {"field_solver_ready": True}]
        ):
            self.job(request("yingmai.static3d", config), expected=2, suffix=f"cfg{i}")
        self.job(
            request(
                "yingmai.static24", inputs=[{"asset_id": "x", "role": "raw_roi24", "sha256": "0" * 64}]
            ),
            expected=3,
            suffix="hash",
        )

    def test_unknown_top_level_and_occupied_staging(self):
        req = request("yingmai.static24", command="example")
        path = self.tmp / "request.json"
        path.write_text(json.dumps(req))
        self.assertEqual(call("run", "--request", path, "--out", self.tmp / "out").returncode, 2)
        path.write_text(json.dumps(request("yingmai.static24")))
        self.assertEqual(call("run", "--request", path, "--out", self.tmp).returncode, 2)
        self.assertFalse((self.tmp / "result_manifest.json").exists())

    def test_selected_roi_and_changed_classifier(self):
        source = next((ROOT / "handoff/07_原始交接资料").glob("Seismic*.zip"))
        with zipfile.ZipFile(source) as archive:
            for i, (roi, block) in enumerate(
                [("central", 8), ("central", 16), ("cave_peak", 8), ("cave_peak", 16)]
            ):
                _, output = self.job(
                    request("yingmai.static3d", {"roi": roi, "block": block}), suffix=f"other-{i}"
                )
                tag = "baseline" if block == 8 else "block16"
                member = "04_candidates/" + roi + "__" + tag
                truth = np.load(io.BytesIO(archive.read(member + "/labels.npy")), allow_pickle=False)
                np.testing.assert_array_equal(np.load(output["labels"]), truth)
            for i, (params, method) in enumerate(
                [
                    ({"f_high": 0.025}, "F_high_025"),
                    ({"classification_mode": "hysteresis"}, "hysteresis"),
                ]
            ):
                manifest, _ = self.job(
                    request("yingmai.static3d", {"roi": "fault_track", "block": 8, **params}),
                    suffix=f"cl-{i}",
                )
                baseline = json.loads(
                    archive.read("04_candidates/fault_track__" + method + "/metrics.json")
                )
                for key in ("C", "F", "flow", "exchange"):
                    self.assertEqual(manifest["metrics"][key], baseline[key], key)

    def test_changed_synthetic_parameters_and_original_well_rows(self):
        fixed, files = self.job(request("synthetic.threephase_wells"))
        with zipfile.ZipFile(
            next((ROOT / "handoff/07_原始交接资料").glob("*模型改进*.zip"))
        ) as archive:
            ref = list(
                csv.DictReader(
                    io.StringIO(archive.read("results/合成井控切换.csv").decode("utf-8-sig"))
                )
            )
        with files["well_series"].open(encoding="utf-8-sig") as stream:
            computed = list(csv.DictReader(stream))
        self.assertEqual(len(computed), len(ref))
        for a, b in zip(computed, ref):
            for key in b:
                if key in ("well", "requested_mode", "active_mode", "completed_nodes") or not b[key]:
                    self.assertEqual(a[key], b[key])
                else:
                    self.assertAlmostEqual(float(a[key]), float(b[key]), places=8)
        rerun, _ = self.job(request("synthetic.threephase_wells", {"dt_days": 0.1}), suffix="dt")
        self.assertGreater(rerun["metrics"]["steps"], fixed["metrics"]["steps"])
        alt, f = self.job(
            request("synthetic.esmda", {"seed": 42, "ensemble_size": 4, "iterations": 1}), suffix="ens"
        )
        self.assertEqual(alt["metrics"]["member_forward_runs"], 4)
        with np.load(f["ensemble_parameters"]) as arr:
            self.assertEqual(arr["log_multiplier_by_update"].shape, (2, 4))
            self.assertFalse(np.array_equal(*arr["log_multiplier_by_update"]))

    def test_runtime_field_gates_and_pinned_schema(self):
        from core.registry import ENGINES
        from core.cli import check_request
        from core.io import JobIssue

        for name in ("job_request.schema.json", "result_manifest.schema.json"):
            self.assertEqual((SCHEMAS / name).read_bytes(), (ROOT / "core/schemas" / name).read_bytes())
        for engine in ENGINES:
            if engine.availability == "runnable_verified":
                continue
            req = request(
                "yingmai.static24",
                data_kind=engine.kind,
                operation=engine.operation,
                engine_id=engine.engine_id,
            )
            with self.assertRaises(JobIssue) as context:
                check_request(req)
            self.assertEqual(context.exception.exit_code, 3)
            self.assertTrue(set(engine.missing) <= set(context.exception.required))
        self.job(request("synthetic.threephase_wells", model_version_id="yingmai-static"), expected=3)
        self.job(
            request("yingmai.full_graph", resource_limits={"memory_mb": 1}), expected=3, suffix="memory"
        )

    def test_sample_selection_integrity_and_atomic_failure(self):
        from unittest.mock import patch
        from core.cli import process
        from core.io import JobIssue, resolve_inputs
        from core.registry import ASSETS, REGISTRY

        engine = REGISTRY["yingmai.static24"]
        with patch.dict(ASSETS, {"raw_roi24": dict(ASSETS["raw_roi24"], sha256="0" * 64)}):
            with self.assertRaises(JobIssue) as context:
                resolve_inputs(engine, [])
            self.assertEqual(context.exception.code, "ASSET_INTEGRITY")
        self.job(request("yingmai.static24", {"sample_id": "well_schedule"}), expected=2)

        def fail(_engine, _config, _assets, output, _events):
            output.json("intermediate", "partial.json", {"state": "incomplete"})
            raise ArithmeticError("simulated numerical failure")

        temp = self.tmp / "partial"
        temp.mkdir()
        with patch("core.cli.dispatch", side_effect=fail):
            self.assertEqual(process(request("yingmai.static24"), temp, lambda *a, **k: None), 1)
        self.assertEqual([p.name for p in temp.iterdir()], ["result_manifest.json"])
        manifest = load_json(temp / "result_manifest.json")
        self.assertEqual(manifest["artifacts"], [])
        self.assertEqual(manifest["error"]["code"], "ENGINE_FAILED")

    def test_explicit_synthetic_schedule(self):
        event = {
            "day": 0,
            "wells": [
                {"well": "I", "control": "inject_water_rate", "target": 1.0},
                {"well": "P", "control": "produce_bhp", "target": 19.85},
            ],
        }
        m, files = self.job(request("synthetic.threephase_wells", {"events": [event]}))
        self.assertEqual(m["metrics"]["active_modes"], ["bhp", "rate"])
        self.assertEqual(load_json(files["well_controls"])["schedule_source"], "request.config.events")
        with files["well_series"].open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                if row["well"] == "I":
                    self.assertAlmostEqual(float(row["water_sc_m3d"]), 1.0)
        self.job(
            request("synthetic.threephase_wells", {"events": [dict(event, day=0.1)]}),
            expected=2,
            suffix="invalid",
        )
