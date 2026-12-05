"""Real ROI owner, immutable edit transactions and V1 scene contract."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from datahub.store import current
from datahub import voxels
from datahub.api import dispatch as read_baseline_data
from server.model_edits import ModelEdits
from server.store import Fault, Store, now
from server.wire import encode_scene


class ModelEditTests(unittest.TestCase):
    root = "yingmai-static"
    namespace = "fault_track__baseline"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))
        self.edits = ModelEdits(self.store)
        self.db = current()
        self.model = self.db.model(self.namespace)
        self.grid = voxels.grid(self.db, self.model, "labels")
        self.classes = voxels.grid(self.db, self.model, "classes")

    def request(self, method, path, body=None, **query):
        return self.edits.dispatch(method, path, query, body or {})

    def draft(self, model=None):
        return self.request(
            "POST",
            f"/models/{model or self.root}/edit-drafts",
            {
                "namespace": self.namespace,
                "actor": "test-operator",
            },
        )["id"]

    def preview(self, draft, *operations):
        return self.request(
            "POST",
            f"/edit-drafts/{draft}/preview",
            {"operations": operations_list(operations)},
        )

    def commit(self, draft, expected_hash):
        return self.request(
            "POST", f"/edit-drafts/{draft}/commit", {"expected_hash": expected_hash}
        )

    def query(self, child, resource, **query):
        return self.edits.scene_dispatch(
            "/data/" + resource, {"model_version_id": child, **query}
        )

    def test_merge_and_split_preserve_real_ownership_and_native_view(self):
        self.assertEqual(self.grid.shape, (64, 80, 64))
        original = np.argwhere(np.isin(self.grid, [2, 5])) + self.model["origin"]
        self.assertEqual(
            len(set(self.classes[tuple((original - self.model["origin"]).T)])), 1
        )
        draft = self.draft()
        p = self.preview(draft, {"op": "merge", "node_ids": [2, 5]})
        merged = p["events"][0]["after"]["node_ids"][0]
        child = self.commit(draft, p["expected_hash"])["child_model_id"]
        self.assertEqual(self.store.obj(child, "models")["parent_id"], self.root)
        owner = self.query(child, "ownership", id=str(merged), limit="2048")
        self.assertEqual(owner["items"], original.tolist())
        self.assertEqual(p["before"]["assigned"], p["after"]["assigned"])
        self.assertEqual(p["before"]["class_voxels"], p["after"]["class_voxels"])
        self.assertLess(p["after"]["nodes"], p["before"]["nodes"])
        self.assertEqual(self.grid[tuple(original[0] - self.model["origin"])], 2)
        node = self.query(child, "node", id=str(merged))
        self.assertEqual(node["xyz"], original.mean(axis=0)[[1, 0, 2]].tolist())
        il, xl, k = map(str, original[-1])
        voxel = self.query(child, "voxel", il=il, xl=xl, k=k)
        self.assertEqual(voxel["owner"], merged)
        scene = self.query(child, "scene", view="units", node=str(merged))
        self.assertEqual(scene["layers"][0]["namespace"], child)
        self.assertEqual(scene["layers"][0]["primitive"], "triangles")
        xyz = np.asarray(scene["layers"][0]["xyz"]).reshape(-1, 3)
        self.assertTrue(
            np.all(xyz.min(axis=0) == original[:, [1, 0, 2]].min(axis=0) - 0.5)
        )
        self.assertTrue(
            np.all(xyz.max(axis=0) == original[:, [1, 0, 2]].max(axis=0) + 0.5)
        )
        self.assertTrue(encode_scene(scene).startswith(b"NDG1"))
        d2 = self.draft(child)
        cut = int(original[:, 2].max())
        split = self.preview(
            d2, {"op": "split", "node_id": merged, "axis": "k", "index": cut}
        )
        grandchild = self.commit(d2, split["expected_hash"])["child_model_id"]
        ids = split["events"][0]["after"]["node_ids"]
        owned = [
            self.query(grandchild, "ownership", id=str(i), limit="2048")["items"]
            for i in ids
        ]
        self.assertEqual(sorted(owned[0] + owned[1]), original.tolist())
        self.assertTrue(all(v[2] < cut for v in owned[0]))
        self.assertTrue(all(v[2] >= cut for v in owned[1]))
        edges = self.query(grandchild, "edges", node=str(ids[0]))["items"]
        self.assertFalse(any({x["src"], x["dst"]} == set(ids) for x in edges))
        self.assertTrue(
            all(x["status"] == "candidate" and x["parent_edges"] for x in edges)
        )
        mappings = self.request(
            "GET", f"/models/{grandchild}/mappings", parent_id=str(merged)
        )
        self.assertEqual(sum(m["voxels"] for m in mappings["items"]), len(original))
        self.assertEqual(len(mappings["items"]), 2)
        history = self.request("GET", f"/models/{grandchild}/edit-history")["items"]
        self.assertEqual([x["child_model_id"] for x in history], [child, grandchild])
        self.assertEqual(history[1]["actor"], "test-operator")

    def test_guards_and_version_scoped_result_invalidation(self):
        d = self.draft()
        for invalid in [
            {
                "op": "split",
                "node_id": 2,
                "groups": [[[892, 1090, 188]], [[892, 1090, 188]]],
            },
            {"op": "merge", "node_ids": [1, 3760]},
            {"op": "close_edge", "edge_id": "flow:1"},
            {
                "op": "set_parameter",
                "node_id": 2,
                "parameter": "PV",
                "unit": "m3",
                "value": 4,
                "bounds": [1, 3],
                "source": "record A",
            },
            {
                "op": "set_parameter",
                "edge_id": "flow:1",
                "parameter": "WI",
                "unit": "m3*mPa.s/(d*MPa)",
                "value": 2,
                "bounds": [1, 3],
                "source": "record A",
            },
        ]:
            with self.subTest(op=invalid), self.assertRaises(Fault):
                self.preview(d, invalid)
        p = self.preview(d, {"op": "close_edge", "edge_id": "flow:1", "approved": True})
        self.assertIn("simulation", p["invalidation"]["incompatible"])
        baseline_run = read_baseline_data(
            "/data/dynamic", {"roi": "fault_track", "node": "2"}
        )
        self.assertGreater(len(baseline_run["node_pressure_star"]), 1)
        child = self.commit(d, p["expected_hash"])["child_model_id"]
        e = self.query(child, "edge", id="flow:1")
        self.assertEqual(e["status"], "closed")
        contact = self.query(child, "contact", id="flow:1")
        face = self.query(child, "face", id=contact["items"][0]["id"])
        self.assertEqual(contact["total"], 2)
        self.assertEqual(face["src_voxel"], contact["items"][0]["src_voxel"])
        self.assertEqual(
            len(self.query(child, "scene", view="contacts", edge="flow:1")["layers"]), 3
        )
        for resource, query in [
            ("dynamic", {}),
            ("scene", {"view": "dynamic"}),
            ("compare", {}),
        ]:
            with self.assertRaises(Fault) as cm:
                self.query(child, resource, **query)
            self.assertEqual(cm.exception.status, 409)
        with self.store.db() as conn:
            conn.execute(
                "INSERT INTO jobs(id, project_id, model_id, operation, engine_id, status, phase, request, request_hash, created_at) "
                "VALUES('prior-run','yingmai',?,'simulate','test-engine','succeeded','published','{}','test',?)",
                (self.root, now()),
            )
        self.assertIsNone(self.request("GET", "/jobs/prior-run/view"))
        with self.assertRaises(Fault) as cm:
            self.request("GET", "/jobs/prior-run/view", model_version_id=child)
        self.assertEqual(cm.exception.code, "EDIT_RESULT_INVALIDATED")
        manifest = self.store.obj(child, "models")["manifest"]
        self.assertEqual(len(manifest["geometry_hash"]), 64)
        self.assertEqual(len(manifest["physics_hash"]), 64)
        with self.assertRaises(Fault) as cm:
            self.query(child, "node", id="2", project_id="some-other-project")
        self.assertEqual(cm.exception.status, 404)
        d2 = self.draft(child)
        p2 = self.preview(
            d2, {"op": "restore_edge", "edge_id": "flow:1", "approved": True}
        )
        restored = self.commit(d2, p2["expected_hash"])["child_model_id"]
        self.assertEqual(self.query(restored, "edge", id="flow:1")["status"], "active")
        self.assertEqual(self.query(child, "edge", id="flow:1")["status"], "closed")

    def test_explicit_split_candidate_and_sourced_parameters(self):
        owner = np.argwhere(self.grid == 2) + self.model["origin"]
        for i, cell in enumerate(owner):
            if np.any(np.abs(owner - cell).sum(axis=1) == 1):
                break
        single, rest = owner[i : i + 1].tolist(), np.delete(owner, i, axis=0).tolist()
        d = self.draft()
        split = self.preview(d, {"op": "split", "node_id": 2, "groups": [single, rest]})
        a, b = split["events"][0]["after"]["node_ids"]
        candidate_preview = self.preview(
            d, *split["operations"], {"op": "add_edge_candidate", "src": a, "dst": b}
        )
        eid = candidate_preview["events"][1]["after"]["id"]
        proposal = self.commit(d, candidate_preview["expected_hash"])["child_model_id"]
        self.assertRegex(eid, r"^flow:[1-9]\d*$")
        candidate = self.query(proposal, "edge", id=eid)
        self.assertEqual(candidate["status"], "candidate")
        self.assertFalse(candidate["active"])
        self.assertTrue(candidate["attributes"]["P"]["src"]["valid_count"] > 0)
        self.assertEqual(self.query(proposal, "ownership", id=str(a))["items"], single)
        d2 = self.draft(proposal)
        for op, code in [
            (
                {"op": "set_edge_status", "edge_id": eid, "status": "active"},
                "EDIT_APPROVAL",
            ),
            ({"op": "add_edge_candidate", "src": a, "dst": b}, "EDIT_DUPLICATE"),
            (
                {
                    "op": "set_parameter",
                    "node_id": a,
                    "parameter": "PV",
                    "unit": "m3",
                    "value": 4,
                    "bounds": [1, 8],
                },
                "EDIT_INPUT",
            ),
        ]:
            with self.subTest(op=op), self.assertRaises(Fault) as cm:
                self.preview(d2, op)
            self.assertEqual(cm.exception.code, code)
        units = self.request("GET", f"/models/{proposal}/edit-source")[
            "parameter_units"
        ]
        parameters = {
            "bounds": [1, 8],
            "value": 4,
            "source": "approved research note 23",
        }
        exchange_id = self.query(proposal, "edges", kind="exchange")["items"][0]["id"]
        p = self.preview(
            d2,
            {
                "op": "set_edge_status",
                "edge_id": eid,
                "status": "active",
                "approved": True,
            },
            {
                "op": "set_parameter",
                "node_id": a,
                "parameter": "PV",
                "unit": units["PV"],
                **parameters,
            },
            {
                "op": "set_parameter",
                "edge_id": eid,
                "parameter": "Tflow",
                "unit": units["Tflow"],
                **parameters,
            },
            {
                "op": "set_parameter",
                "edge_id": exchange_id,
                "parameter": "Tex",
                "unit": units["Tex"],
                **parameters,
            },
        )
        result = self.commit(d2, p["expected_hash"])["child_model_id"]
        self.assertTrue(self.query(result, "edge", id=eid)["active"])
        self.assertEqual(
            self.query(result, "edge", id=eid)["parameters"]["Tflow"]["value"], 4
        )
        node = self.query(result, "node", id=str(a))
        self.assertEqual(node["PV"]["status"], "manual_unverified")
        self.assertIsNone(node["pv"])
        self.assertEqual(node["PV"]["source"], parameters["source"])
        self.assertFalse(self.store.gate(result)["ready"])
        d3 = self.draft(result)
        with self.assertRaises(Fault) as cm:
            self.preview(d3, {"op": "merge", "node_ids": [a, b]})
        self.assertEqual(cm.exception.code, "EDIT_INVENTORY")

    def test_reopen_export_and_scope(self):
        d = self.draft()
        p = self.preview(d, {"op": "close_edge", "edge_id": "flow:1", "approved": True})
        child = self.commit(d, p["expected_hash"])["child_model_id"]
        self.edits = ModelEdits(Store(Path(self.temp.name)))
        self.assertEqual(self.query(child, "edge", id="flow:1")["status"], "closed")
        archive = self.edits.export_members("yingmai")
        prefix = f"model-edits/{child}/"
        self.assertEqual(
            set(archive),
            {
                prefix + name
                for name in (
                    "manifest.json",
                    "audit.json",
                    "mappings.json",
                    "snapshot.npz",
                )
            },
        )
        self.assertEqual(
            json.loads(archive[prefix + "audit.json"])["actor"], "test-operator"
        )
        with np.load(
            BytesIO(archive[prefix + "snapshot.npz"]), allow_pickle=False
        ) as data:
            self.assertTrue(np.array_equal(data["owner"], self.grid))
        pid = self.store.new_project(
            {"name": "second project", "import_from": "yingmai"}
        )["id"]
        self.assertEqual(self.edits.export_members(pid), {})
        with self.assertRaises(Fault) as cm:
            self.request("GET", f"/edit-drafts/{d}", project_id=pid)
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(Fault) as cm:
            self.query(child, "scene", model="central__baseline")
        self.assertEqual(cm.exception.status, 409)
        self.assertIsNone(self.query(self.root, "scene"))
        source = self.request(
            "GET", f"/models/{self.root}/edit-source", namespace="full__baseline"
        )
        self.assertFalse(source["editable"])
        self.assertTrue(source["blockers"])

    def test_replace_cancel_and_concurrent_commit(self):
        draft_one, draft_two = self.draft(), self.draft()
        op = {"op": "set_node_status", "node_id": 2, "status": "candidate"}
        p1, p2 = self.preview(draft_one, op), self.preview(draft_two, op)
        updated = self.preview(draft_one, {**op, "node_id": 5})
        with self.assertRaises(Fault) as cm:
            self.commit(draft_one, p1["expected_hash"])
        self.assertEqual(cm.exception.status, 409)

        def attempt(draft, preview):
            try:
                return self.commit(draft, preview["expected_hash"])
            except Fault as e:
                return e.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(attempt, draft_one, updated)
            second = pool.submit(attempt, draft_two, p2)
            results = [first.result(), second.result()]
        self.assertEqual(sum(isinstance(x, dict) for x in results), 1)
        self.assertIn(409, results)
        success = next(x for x in results if isinstance(x, dict))
        source = self.request("GET", f"/models/{self.root}/edit-source")
        self.assertEqual(source["head_model_id"], success["child_model_id"])
        cancel = self.draft(success["child_model_id"])
        p = self.preview(cancel, {**op, "node_id": 10})
        self.assertEqual(
            self.request("POST", f"/edit-drafts/{cancel}/cancel")["status"], "cancelled"
        )
        with self.assertRaises(Fault):
            self.commit(cancel, p["expected_hash"])
        self.assertEqual(len(self.store.list_objects("yingmai", "models")), 3)


def operations_list(operations):
    return [
        {
            "reason": "reviewed native interface",
            "evidence": "ROI owner and face query",
            **op,
        }
        for op in operations
    ]
