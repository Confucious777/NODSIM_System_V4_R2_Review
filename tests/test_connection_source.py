"""Regression checks for pinned source contacts on the Yingmai engineering model."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from server.connection_trace import GEOMETRY_ROLE, connection_trace
from server.store import Fault


class ConnectionSourceTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        geometry = self.root / "geometry.npz"
        np.savez(geometry, pairs=[[0, 1], [1, 2], [0, 2]], face_area=[10., 2., 4.],
                 role=[2, 1, 3], xyz=[[10., 0., 0.], [20., 0., 0.], [30., 0., 0.]])
        self.mapping = self.root / "mapping.npz"
        np.savez(self.mapping, geometry_patch=[0, 1, 2], owner=[0, 1, 0])
        self.asset = {
            "path": geometry.name,
            "size_bytes": geometry.stat().st_size,
            "sha256": hashlib.sha256(geometry.read_bytes()).hexdigest(),
            "asset_id": "fixture.geometry",
        }
        self.model = {"id": "field", "scientific_type": "s04_field_prior",
                      "artifact_bindings": {"source_mapping": {"sha256": "fixture-mapping"}}}
        self.link = {"a": 0, "b": 1, "Tflow": 3., "Tex": 0., "source_interfaces": 2,
                     "source_flow_area_m2": 10., "source_exchange_area_m2": 2.}
        self.network = {"coordinate_status": "nominal_same_datum_unverified", "links": [self.link]}

    def read(self, **query):
        with patch("server.connection_trace.ROOT", self.root), \
             patch.dict("server.connection_trace.ASSETS", {GEOMETRY_ROLE: self.asset}), \
             patch("server.connection_trace.scientific_models.artifact_path", return_value=self.mapping):
            return connection_trace(None, self.model, self.network, {"id": "flow:0:1", **query})

    def test_paged_contacts_keep_node_order_and_source_asset(self):
        found = self.read(offset="1", limit="1")
        self.assertEqual((found["total"], found["offset"], found["limit"]), (2, 1, 1))
        self.assertEqual(found["source"]["sha256"], self.asset["sha256"])
        self.assertEqual(found["items"], [{"source_index": 1, "patches": [2, 1], "roles": ["Mv", "C"],
                                         "centers_m": [[30., 0., 0.], [20., 0., 0.]],
                                         "area_m2": 2., "source_kind": "exchange"}])

    def test_rejects_source_mismatch_and_unavailable_edges(self):
        for query, code in (({"id": "exchange:0:1"}, 404), ({"limit": "1000"}, 422)):
            with self.subTest(query=query), self.assertRaises(Fault) as failed:
                self.read(**query)
            self.assertEqual(failed.exception.status, code)
        self.link["source_flow_area_m2"] = 11.
        with self.assertRaises(Fault) as failed:
            self.read()
        self.assertEqual(failed.exception.status, 409)
        self.link["source_flow_area_m2"] = 10.
        self.asset["sha256"] = "0" * 64
        with self.assertRaises(Fault) as failed:
            self.read()
        self.assertEqual(failed.exception.status, 409)
