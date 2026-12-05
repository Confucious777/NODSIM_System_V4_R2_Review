"""Project isolation, immutable lineage and physical input acceptance tests."""

import tempfile
import unittest
from pathlib import Path
from server.store import Store, Fault
from server.qc import validate_csv


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def test_isolation_and_lineage(self):
        p = self.db.new_project({"name": "独立实验"})["id"]
        self.assertEqual(self.db.list_objects(p, "models"), [])
        with self.assertRaises(Fault):
            self.db.add_object(
                p, "models", {"name": "bad", "parent_id": "yingmai-static"}
            )
        m = self.db.add_object(p, "models", {"name": "v1", "data_kind": "real_index"})
        self.assertEqual(
            self.db.add_object(p, "models", {"name": "v2", "parent_id": m["id"]})[
                "parent_id"
            ],
            m["id"],
        )
        self.assertFalse(self.db.gate(m["id"])["ready"])

    def test_import_hash_and_qc(self):
        p = self.db.new_project({"name": "QC"})["id"]
        a = self.db.add_asset(
            p,
            {
                "name": "轨迹.csv",
                "role": "trajectory",
                "unit": "m",
                "content": "well,md,x,y,z\nA,0,1,2,3\nA,2,2,3,4\n",
            },
        )
        self.assertEqual(len(a["sha256"]), 64)
        self.assertEqual(a["qc"]["rows"], 2)
        with self.assertRaises(Fault):
            self.db.add_asset(
                p,
                {
                    "name": "轨迹.csv",
                    "role": "trajectory",
                    "unit": "bar",
                    "content": "well,md,x,y,z\nA,0,1,2,3\n",
                },
            )

    def test_cloned_fixture_scope(self):
        p = self.db.new_project({"name": "基线副本", "import_from": "yingmai"})["id"]
        self.assertEqual(len(self.db.list_objects(p, "models")), 2)
        self.assertNotEqual(
            self.db.list_objects(p, "models")[0]["id"], "yingmai-static"
        )
        self.assertEqual(self.db.project(p)["dataset"], "yingmai")


if __name__ == "__main__":
    unittest.main()
