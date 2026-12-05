import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from server.store import Store, Fault
from server.platform_v2 import V2Platform, metadata, SOFTWARE_VERSION


class PlatformV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))
        self.platform = V2Platform(self.store)
        self.project = self.store.new_project({"name": "own V2 workspace"})["id"]
        self.model = self.store.add_object(
            self.project, "models", {"name": "example", "data_kind": "real_index"}
        )["id"]
        content = "il,xl,x,y\n500,610,100,200\n"
        self.asset = self.store.add_asset(
            self.project,
            {
                "name": "registration.csv",
                "content": content,
                "role": "registration",
                "unit": "m",
            },
        )

    def config(self, **updates):
        body = {
            "kind": "registration",
            "name": "nominal mapping",
            "model_id": self.model,
            "data_kind": "real_index",
            "parameters": {"reference_origin": [500, 610, 0]},
            "inputs": [
                {
                    "asset_id": self.asset["id"],
                    "role": "registration",
                    "sha256": self.asset["sha256"],
                }
            ],
        }
        return self.platform.create(self.project, {**body, **updates})

    def test_revision_and_gate(self):
        first = self.config()
        second = self.config(
            parent_id=first["id"], parameters={"reference_origin": [501, 610, 0]}
        )
        self.assertNotEqual(first["config_hash"], second["config_hash"])
        self.assertEqual(second["revision"], 2)
        self.assertEqual(
            self.platform.get(self.project, first["id"])["parameters"][
                "reference_origin"
            ][0],
            500,
        )
        self.assertFalse(first["gate"]["ready"])
        self.assertEqual(first["gate"]["blockers"][0]["code"], "ALGORITHM_PENDING")
        self.assertEqual(first["inputs"][0]["sha256"], self.asset["sha256"])
        self.assertEqual(len(self.platform.list(self.project)), 2)

    def test_untrusted_fields_and_cross_project(self):
        for update, status in [
            ({"ready": True}, 422),
            ({"data_kind": "field"}, 409),
            ({"model_id": "yingmai-static"}, 404),
            ({"parameters": {"raw_input_path": "C:/tmp/file"}}, 422),
            (
                {
                    "inputs": [
                        {
                            "asset_id": self.asset["id"],
                            "role": "registration",
                            "sha256": "0" * 64,
                        }
                    ]
                },
                409,
            ),
        ]:
            with self.subTest(update=update), self.assertRaises(Fault) as ctx:
                self.config(**update)
            self.assertEqual(ctx.exception.status, status)
        self.store.update_project(self.project, {"status": "archived"})
        with self.assertRaises(Fault) as ctx:
            self.config()
        self.assertEqual(ctx.exception.status, 409)

    def test_numeric_physical_and_assimilation_checks(self):
        with self.assertRaises(Fault):
            self.config(kind="physics", parameters={"PV_scale": 0}, inputs=[])
        with self.assertRaises(Fault):
            self.config(
                kind="assimilation",
                parameters={"fit_window": [0, 2], "holdout_window": [2, 4]},
                inputs=[],
            )
        good = self.config(
            kind="assimilation",
            parameters={
                "fit_window": [0, 2],
                "holdout_window": [3, 4],
                "alpha": [2, 2],
            },
            inputs=[],
        )
        self.assertEqual(good["kind"], "assimilation")

    def test_metadata(self):
        self.assertEqual(SOFTWARE_VERSION, "2.0.0")
        capabilities = metadata("capabilities")["items"]
        self.assertGreaterEqual(len(capabilities), 10)
        self.assertTrue(
            all(
                x["availability"] == "reserved"
                for x in capabilities
                if x["operation"] != "inspect_data"
            )
        )
        self.assertEqual(
            next(x for x in capabilities if x["operation"] == "inspect_data")[
                "engine_id"
            ],
            "platform.asset_qc",
        )
        schemas = metadata("config-schema")["items"]
        self.assertEqual(
            {x["kind"] for x in schemas},
            {
                "registration",
                "static_model",
                "connections",
                "reduction",
                "physics",
                "simulation",
                "assimilation",
                "scenario",
                "optimization",
                "ai_plugin",
            },
        )


if __name__ == "__main__":
    unittest.main()
