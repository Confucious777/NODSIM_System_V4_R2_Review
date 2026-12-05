"""Independent checks of native values, per-face evidence, read bounds and model identity."""

import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from datahub import seismic
from datahub.api import dispatch
from datahub.common import KEYS, ROIS
from datahub.store import current
from datahub.test_datahub import BUNDLE, get


class SourceIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = current()
        cls.legacy = zipfile.ZipFile(next(BUNDLE.glob("Seismic_*")))
        cls.increment = zipfile.ZipFile(next(BUNDLE.glob("英买_地震*")))
        cls.addClassCleanup(cls.legacy.close)
        cls.addClassCleanup(cls.increment.close)

    def test_native_cube_values_and_arbitrary_sections(self):
        if not all(self.db.present("segy/" + k) and self.db.present("cache/" + k) for k in KEYS):
            self.skipTest("Native SEG-Y/cache comparison requires both local source families")
        for a in self.db.attrs.values():
            key = a["id"]
            origin = np.asarray(a["origin"])
            path = self.db.disk("cache/" + key)
            cube = np.load(path, mmap_mode="r", allow_pickle=False)
            for i, axis in enumerate(("inline", "crossline", "horizontal")):
                sample = origin + np.array([3, 5, 7])
                rd, cd = seismic.PLANE_AXES[i]
                opts = {
                    "axis": axis,
                    "attr": key,
                    "index": sample[i],
                    "row0": sample[rd],
                    "row1": sample[rd] + 5,
                    "col0": sample[cd],
                    "col1": sample[cd] + 8,
                    "rows": 6,
                    "cols": 9,
                }
                segy = get("slice", source="segy", **opts)
                cached = get("slice", source="cache", **opts)
                self.assertEqual(segy["values"], cached["values"])
                coords = (sample - origin).tolist()
                coords[rd] = slice(coords[rd], coords[rd] + 6)
                coords[cd] = slice(coords[cd], coords[cd] + 9)
                expected = cube[tuple(coords)]
                expected = expected if rd < cd else expected.T
                self.assertEqual(segy["values"], expected.tolist())
        for source in ("cache", "segy"):
            self.assertEqual(
                get("point", attr="D", il=924, xl=1125, k=220, source=source)["value"],
                0.1882404088973999,
            )
            bad = get("point", attr="M", il=568, xl=963, k=189, source=source)
            self.assertEqual(bad["value"], -5.104235503814077e38)
            self.assertEqual(bad["qc"], "suspect_negative")
        self.assertIsNone(
            get("voxel", model="full__block16", il=500, xl=963, k=189)["raw"]["D"]["value"]
        )

    def test_portable_fixed_only_fallback(self):
        a = self.db.attrs["D"]
        fixed = a["fixed"]["inline"]
        with patch.object(self.db, "present", return_value=False):
            self.assertTrue(
                seismic.plane(self.db, {"attr": "D", "axis": "inline", "index": str(fixed)})[
                    "fixed"
                ]
            )
            p = seismic.point(self.db, {"attr": "D", "il": str(fixed), "xl": "603", "k": "7"})
            self.assertEqual(p["source"], a["source"])
            with self.assertRaises(ValueError):
                seismic.point(self.db, {"attr": "D", "il": "505", "xl": "603", "k": "7"})
            with self.assertRaises(ValueError):
                seismic.plane(self.db, {"attr": "D", "axis": "inline", "index": str(fixed + 1)})

    def test_all_roi_face_axes_and_weights(self):
        for roi in ROIS:
            for block in ("baseline", "block16"):
                model = roi + "__" + block
                pre = "04_candidates/" + model + "/"
                labels = np.load(io.BytesIO(self.legacy.read(pre + "labels.npy")))
                with np.load(io.BytesIO(self.legacy.read(pre + "edges.npz"))) as f:
                    edges = np.vstack([f["flow"], f["exchange"]])
                    nf = len(f["flow"])
                # Independently tabulate every differently-owned +axis face by unordered endpoint pair.
                expected = {}
                for axis in range(3):
                    lo = [slice(None)] * 3
                    hi = lo.copy()
                    lo[axis] = slice(None, -1)
                    hi[axis] = slice(1, None)
                    u = labels[tuple(lo)]
                    v = labels[tuple(hi)]
                    q = (u > 0) & (v > 0) & (u != v)
                    pairs = np.sort(np.column_stack((u[q], v[q])), axis=1)
                    for pair, count in zip(*np.unique(pairs, axis=0, return_counts=True)):
                        expected.setdefault(tuple(pair), [0, 0, 0])[axis] = int(count)
                self.assertEqual(len(expected), len(edges))
                self.assertEqual([expected[tuple(e[:2])] for e in edges], edges[:, 2:].tolist())
                # Check representative actual pick geometry and independently sample its two numeric sides.
                row = int(np.argmax(edges[:, 2:].sum(1)))
                eid = f"flow:{row+1}" if row < nf else f"exchange:{row-nf+1}"
                contact = get("contact", model=model, id=eid, limit=2048)
                self.assertEqual(contact["total"], len(contact["items"]))
                for field in ("src", "dst"):
                    pts = np.array([i[field + "_voxel"] for i in contact["items"]])
                    for key in KEYS:
                        sid = "cache/" + key
                        if not self.db.present(sid):
                            continue
                        arr = np.load(self.db.disk(sid), mmap_mode="r", allow_pickle=False)
                        indices = pts - self.db.attrs[key]["origin"]
                        indices[:, 2] += 4 if key == "D" else 0
                        v = arr[tuple(indices.T)].astype("f8")
                        valid = np.isfinite(v) & ((v >= 0) if key == "M" else True)
                        d = contact["attributes"][key][field]
                        self.assertEqual(d["valid_count"], int(valid.sum()))
                        self.assertEqual(
                            d["suspect_count"], int((v < 0).sum()) if key == "M" else 0
                        )
                        (
                            self.assertAlmostEqual(d["mean"], float(v[valid].mean()), places=8)
                            if valid.any()
                            else self.assertIsNone(d["mean"])
                        )
                picked = get("face", model=model, id=contact["items"][-1]["id"])
                self.assertEqual(picked["src_voxel"], contact["items"][-1]["src_voxel"])
                self.assertEqual(
                    get(
                        "voxel",
                        model=model,
                        il=picked["dst_voxel"][0],
                        xl=picked["dst_voxel"][1],
                        k=picked["dst_voxel"][2],
                    )["owner"],
                    contact["dst"],
                )

    def test_full_field_edge_and_missing_evidence(self):
        with np.load(io.BytesIO(self.increment.read("results/全区接触面属性.npz"))) as f:
            missing = np.argwhere(f["valid_count"][0] == 0)
            self.assertGreater(len(missing), 0)
            row, side = missing[len(missing) // 2]
            nf = int(f["n_flow"])
            eid = f"flow:{row+1}" if row < nf else f"exchange:{row-nf+1}"
            attr = get("edge", id=eid)["attributes"]["D"][("src", "dst")[side]]
            self.assertIsNone(attr["mean"])
            self.assertEqual(attr["coverage"], 0)
        if self.db.present("native/full__block16/labels.npy"):
            contact = get("contact", id="flow:137461", limit=2048)
            self.assertEqual(len(contact["items"]), 959)
            face = get("face", id=contact["items"][0]["id"])
            self.assertEqual(face["dst"], 273392)
        self.assertEqual(get("nodes", kind="W")["total"], 0)
        self.assertIsNone(get("catalog")["counts"]["W"])

    def test_cross_version_exact_ownership_and_comparison(self):
        model = "fault_track__block16"
        other = "fault_track__baseline"
        r = get("ownership", id=558, model=model, other=other, limit=2048)
        self.assertEqual(r["total"], 1215)
        self.assertEqual(sum(e["voxels"] for e in r["overlap"]["items"]), 1215)
        p = "04_candidates/" + other + "/"
        labels = np.load(io.BytesIO(self.legacy.read(p + "labels.npy")))
        pos = np.asarray(r["items"]) - np.asarray(self.db.models[other]["origin"])
        ids, counts = np.unique(labels[tuple(pos.T)], return_counts=True)
        self.assertEqual(
            r["overlap"]["items"],
            [{"label": int(k), "voxels": int(c)} for k, c in zip(ids, counts)],
        )
        for roi in ("full", *ROIS):
            fine = get("scene", view="fine", roi=roi, limit=60)
            coarse = get("scene", view="coarse", roi=roi, limit=60)
            self.assertEqual(fine["roi"], coarse["roi"])
            self.assertEqual(fine["bounds_il_xl_k"], coarse["bounds_il_xl_k"])
        with self.assertRaises(ValueError):
            get("compare", model=model, other="central__baseline")

    def test_source_sha_ranges_measurements_and_namespaces(self):
        sha = json.loads(self.increment.read("交付哈希.json"))
        for member, h in sha.items():
            self.assertEqual(get("sources", id="increment/" + member)["sha256"], h)
        raw = self.increment.read("results/合成井控切换.csv")
        key = "increment/results/合成井控切换.csv"
        self.assertEqual(get("sources", id=key)["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(get("export", id=key, offset=10, length=75)[0], raw[10:85])
        self.assertEqual(get("series", name="well")["total"], 16)
        expected = {"schur": 252, "errors": 6, "comparison": 756, "face_checks": 16}
        self.assertEqual({k: get("measurements", name=k)["total"] for k in expected}, expected)
        r = get("measurements", name="schur", roi="fault_track", block=16, axis="k", mode="steady")
        self.assertTrue(r["rows"])
        self.assertIn("elapsed_all_steps_s", r["rows"][0])
        self.assertGreater(r["rows"][0]["elapsed_all_steps_s"], 0)
        for name, q in [
            ("slice", {"rows": 257}),
            ("dynamic", {"model": "full__block16"}),
            ("dynamic", {"model": "central__baseline"}),
            ("dynamic", {"step": 6}),
            ("export", {"id": "bundle/legacy", "length": 8 * 1024**2 + 1}),
            ("scene", {"view": "velocity"}),
            ("contact", {"model": "cave_peak__baseline", "id": "flow:1"}),
        ]:
            with self.assertRaises(ValueError):
                get(name, **q)

    def test_bounded_scene_selection_and_source_details(self):
        for view in get("catalog")["views"]:
            scene = get("scene", view=view, limit=1)
            self.assertEqual(sum(len(x["ids"]) for x in scene["layers"]), 1)
        point = get("scene", view="network", kind="F", node=355572, limit=3)
        self.assertTrue(all(x["kind"] == "F" for x in point["layers"]))
        selected = get("node", id=355572)
        pinned = get("scene", view="network", kind=selected["kind"], node=355572, limit=3)
        self.assertIn(355572, pinned["layers"][0]["ids"])
        lines = get("scene", view="network", kind="flow", edge="flow:137461", limit=3)
        self.assertIn("flow:137461", lines["layers"][0]["ids"])
        self.assertEqual(get("attribute", attr="D")["metadata"]["vertical_domain"], "unknown")
        self.assertEqual(get("nodes", id="", component="")["total"], 355572)
        with self.assertRaises(ValueError):
            dispatch("/data/sources", {"id": ["bundle/legacy"]})

    def test_dynamic_pick_series_and_synthetic_separation(self):
        for roi in ROIS:
            for case in ("steady", "transient"):
                with np.load(
                    io.BytesIO(self.increment.read(f"results/{roi}_{case}_压力与边通量.npz"))
                ) as f:
                    frame = get("dynamic", roi=roi, case=case, node=1)
                    self.assertEqual(
                        frame["node_pressure_star"], f["node_pressure_star"][:, 0].tolist()
                    )
                    edge = "flow:1" if int(f["n_flow"]) else "exchange:1"
                    picked = get("dynamic", roi=roi, case=case, edge=edge)
                    self.assertEqual(picked["edge_flux_star"], f["edge_flux_star"][:, 0].tolist())
                    self.assertEqual(picked["times"], f["times"].tolist())
                    self.assertEqual(picked["unit"], "dimensionless")
        history = get("series", name="history")
        self.assertEqual(history["data_kind"], "synthetic")
        self.assertEqual([r["use"] for r in history["rows"]], ["history"] * 3 + ["holdout"] * 2)
