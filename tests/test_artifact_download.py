"""Selected artifact downloads verify the registered result before sending it."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from server.app import Application, File
from server.store import Fault, digest


class ArtifactDownloadTest(unittest.TestCase):
    def test_selected_binary_download_verifies_digest_without_preview_budget(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'published.npz'
            path.write_bytes(b'a' * (129*1024))
            record = {'project_id': 'case-a', 'size_bytes': path.stat().st_size, 'sha256': digest(path)}
            app = object.__new__(Application)
            empty = SimpleNamespace(dispatch=lambda *_: None)
            app.v2 = app.edits = app.workflows = empty
            app.s = SimpleNamespace()
            app.worker = SimpleNamespace(artifact=lambda _: (record, path))
            route = '/artifacts/artifact-one/download'
            query = {'project_id': 'case-a', 'verify': '1'}
            self.assertIsInstance(app.dispatch('GET', route, query, {}), File)
            with self.assertRaises(Fault) as preview:
                app.dispatch('GET', route, {**query, 'preview': '1'}, {})
            self.assertEqual(preview.exception.status, 422)
            path.write_bytes(b'b' * record['size_bytes'])
            with self.assertRaises(Fault) as tampered:
                app.dispatch('GET', route, query, {})
            self.assertEqual(tampered.exception.status, 409)
            with self.assertRaises(Fault) as boundary:
                app.dispatch('GET', route, {**query, 'project_id': 'case-b'}, {})
            self.assertEqual(boundary.exception.status, 404)
