"""Integration checks against independent original bytes. Run from the project root."""

import csv
import hashlib
import io
import json
from pathlib import Path
import unittest
import zipfile

import numpy as np

from datahub.api import dispatch

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "handoff" / "07_原始交接资料"


def get(path, **q):
    return dispatch("/data/" + path, {k: str(v) for k, v in q.items()})


class FieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.legacy = zipfile.ZipFile(next(BUNDLE.glob("Seismic_*")))
        cls.update = zipfile.ZipFile(next(BUNDLE.glob("英买_地震*")))
        cls.addClassCleanup(cls.legacy.close)
        cls.addClassCleanup(cls.update.close)

    def test_graph(self):
        self.assertEqual(get("nodes")["total"], 355572)
        self.assertEqual(get("edges")["total"], 293491)
        self.assertEqual(get("nodes", kind="C")["total"], 13493)
        for kind, last in [("flow", 186274), ("exchange", 107217)]:
            with np.load(io.BytesIO(self.legacy.read("03_static_network/edges.npz"))) as f:
                endpoints = f[kind][-1]
            row = get("edge", id=f"{kind}:{last}")
            self.assertEqual([row["src"], row["dst"], *row["faces"]], endpoints.tolist())
            self.assertIn(
                row["id"], [e["id"] for e in get("edges", node=row["dst"], kind=kind)["items"]]
            )
        data, _ = get("vtp")
        self.assertEqual(data, self.legacy.read("03_static_network/network.vtp"))

    def test_scene_contract(self):
        for view in ("network", "fine", "coarse", "units", "contacts", "seismic", "dynamic"):
            with self.subTest(view=view):
                s = get("scene", view=view, limit=1200)
                json.dumps(s, allow_nan=False)
                self.assertEqual(s["domain"], "native_index")
                self.assertTrue(s["layers"])
                self.assertLessEqual(sum(len(x["ids"]) for x in s["layers"]), 1200)
                for layer in s["layers"]:
                    v = {"points": 1, "lines": 2, "triangles": 3}[layer["primitive"]]
                    self.assertGreater(len(layer["ids"]), 0)
                    self.assertEqual(len(layer["xyz"]), len(layer["ids"]) * v * 3)
                    self.assertTrue(np.isfinite(layer["xyz"]).all())
                    if "colors" in layer:
                        self.assertEqual(len(layer["colors"]), len(layer["xyz"]))
                        self.assertTrue(
                            np.logical_and(
                                np.array(layer["colors"]) >= 0, np.array(layer["colors"]) <= 1
                            ).all()
                        )
                    else:
                        self.assertRegex(layer["color"], r"^#[\da-fA-F]{6}$")
        self.assertEqual(get("scene", view="fine", roi="full")["model"], "full__baseline")

    def test_seismic_scene_honors_three_plane_positions_and_display_range(self):
        initial = get("scene", view="seismic", attr="C", limit=1200)
        indexes = [item["index"] for item in initial["planes"]]
        view = get("scene", view="seismic", attr="C", limit=1200,
                   il=indexes[0]+1, xl=indexes[1]+1, k=indexes[2]+1, display_min=0, display_max=1)
        self.assertEqual([item["index"] for item in view["planes"]], [i+1 for i in indexes])
        self.assertEqual(view["display_range"], [0, 1])
        self.assertEqual([view["legend"]["min"], view["legend"]["max"]], [0, 1])
        self.assertNotEqual(view["layers"][0]["colors"], initial["layers"][0]["colors"])
        with self.assertRaises(ValueError):
            get("scene", view="seismic", attr="C", limit=1200, display_min=1, display_max=0)

    def test_seismic(self):
        meta = json.loads(self.legacy.read("01_data_audit/grid_metadata.json"))
        for attr, m in zip("DFCVPMIR", meta, strict=True):
            p = "01_data_audit/原始剖面与道头/" + m["folder"] + "/"
            with np.load(io.BytesIO(self.legacy.read(p + "slices_raw.npz"))) as a:
                for axis in ["inline", "crossline", "horizontal"]:
                    s = get("slice", attr=attr, axis=axis, rows=9, cols=11)
                    self.assertEqual(s["shape"], list(a[axis].shape))
                    self.assertEqual(s["values"][-1][-1], a[axis][-1, -1])
                il = m["inline_min"] + int(a["inline_index_0"])
                xl = m["crossline_min"] + 2
                self.assertEqual(
                    get("point", attr=attr, il=il, xl=xl, k=5)["value"], a["inline"][5, 2]
                )
            self.assertEqual(
                sum(r["count"] for r in get("histogram", attr=attr)["bins"]), m["sample_total"]
            )

    def test_owner_dynamic_and_faces(self):
        model = "fault_track__block16"
        d = "04_candidates/" + model + "/"
        labels = np.load(io.BytesIO(self.legacy.read(d + "labels.npy")))
        origin = (
            np.array([500, 610, 0])
            + np.array(json.loads(self.legacy.read(d + "config.json"))["bounds"])[:, 0]
        )
        for p in ([0, 0, 0], np.argwhere(labels == 558)[0]):
            il, xl, k = p + origin
            self.assertEqual(
                get("voxel", model=model, il=il, xl=xl, k=k)["label"], labels[tuple(p)]
            )
        with np.load(io.BytesIO(self.legacy.read(d + "edges.npz"))) as f:
            for kind in ("flow", "exchange"):
                i = int(f[kind][:, 2:].sum(1).argmax())
                a, b, *counts = f[kind][i]
                edge = get("contact", model=model, id=f"{kind}:{i+1}", limit=2048)
                self.assertEqual(edge["face_counts"], counts)
                self.assertEqual(edge["face_total"], sum(counts))
                for face in edge["items"]:
                    self.assertEqual(
                        {
                            int(labels[tuple(np.array(face[key]) - origin)])
                            for key in ("src_voxel", "dst_voxel")
                        },
                        {a, b},
                    )
        for roi in ["cave_peak", "central", "fault_track"]:
            for case in ["steady", "transient"]:
                with np.load(
                    io.BytesIO(self.update.read(f"results/{roi}_{case}_压力与边通量.npz"))
                ) as f:
                    result = get("dynamic", roi=roi, case=case, step=len(f["times"]) - 1)
                    self.assertEqual(
                        result["node_pressure_star"], f["node_pressure_star"][-1].tolist()
                    )
                    self.assertEqual(result["edge_flux_star"], f["edge_flux_star"][-1].tolist())
                    self.assertEqual(result["edge_endpoints"], f["edge_endpoints"].tolist())

    def test_sources_series_and_guards(self):
        row = get("edge", id="flow:137461")
        self.assertEqual([row["src"], row["dst"], sum(row["faces"])], [271994, 273392, 959])
        with np.load(io.BytesIO(self.update.read("results/全区接触面属性.npz"))) as f:
            for j, k in enumerate(f["attributes"]):
                for side, name in enumerate(("src", "dst")):
                    d = row["attributes"][k][name]
                    c = int(f["valid_count"][j, 137460, side])
                    self.assertEqual(d["coverage"], c / 959)
                    self.assertEqual(d["mean"], f["raw_sum"][j, 137460, side] / c if c else None)
        shut = [r for r in get("series", name="well")["rows"] if r["active_mode"] == "shut"]
        self.assertTrue(shut)
        self.assertIsNone(shut[0]["bhp_mpa"])
        self.assertEqual(len(get("series", name="history")["rows"]), 5)
        with self.assertRaises(KeyError):
            dispatch("/data/foo", {})
        with self.assertRaises(ValueError):
            get("export", id="../../AGENTS.md")
        with self.assertRaises(ValueError):
            get("edge", id="exchange:0")
        with self.assertRaises(ValueError):
            get("voxel", model="../../", il=0, xl=0, k=0)


if __name__ == "__main__":
    unittest.main()
