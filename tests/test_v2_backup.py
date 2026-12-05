import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from scripts.workspace_backup import archive_workspace, restore_workspace
from server.platform_v2 import V2Platform
from server.store import Store


class WorkspaceBackupTests(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            original = Store(root / "workspace")
            config = V2Platform(original).create(
                "yingmai",
                {
                    "name": "已登记的研究域",
                    "kind": "registration",
                    "model_id": "yingmai-static",
                },
            )
            file = root / "workspace" / "workflow-v2-results" / "test.json"
            file.parent.mkdir()
            file.write_text("test-only file", encoding="utf-8")
            arc = root / "snapshot.zip"
            self.assertEqual(archive_workspace(original.base, arc), 2)
            self.assertEqual(restore_workspace(arc, root / "recovered"), 2)
            copied = Store(root / "recovered")
            self.assertEqual(V2Platform(copied).get("yingmai", config["id"]), config)
            self.assertEqual(
                (copied.base / "workflow-v2-results/test.json").read_text(
                    encoding="utf-8"
                ),
                "test-only file",
            )

    def test_invalid_archive_does_not_publish(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            arc = root / "bad.zip"
            keys = ["../escaped", "platform.sqlite3"]
            with zipfile.ZipFile(arc, "w") as z:
                z.writestr(
                    "backup-manifest.json",
                    json.dumps(
                        {
                            "schema_version": "2.0-workspace-backup",
                            "files": {x: {"bytes": 0, "sha256": "x"} for x in keys},
                        }
                    ),
                )
                for name in keys:
                    z.writestr(name, b"")
            with self.assertRaises(ValueError):
                restore_workspace(arc, root / "restore")
            self.assertFalse((root / "restore").exists())
            self.assertFalse((root / "escaped").exists())


if __name__ == "__main__":
    unittest.main()
