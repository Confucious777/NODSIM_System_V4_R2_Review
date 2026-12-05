"""Write a byte-identical copy of a registered asset into the generated exports directory."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

from .common import STORE, checked
from .inventory import CHUNK, digest_stream
from .store import current


@contextmanager
def source_stream(db, key):
    record = db.record(key)
    if record["storage"] == "disk":
        with db.disk(key).open("rb") as f:
            yield f
        db.disk(key)
    else:
        with zipfile.ZipFile(db.disk(record["archive"])) as z, z.open(record["member"]) as f:
            yield f
        db.disk(record["archive"])


def export_to_disk(key):
    db = current()
    r = db.record(key)
    name = Path(r["name"]).name
    checked(
        name not in ("", ".", "..") and "/" not in name and "\\" not in name,
        "Invalid registered filename",
    )
    directory = STORE / "exports" / r["sha256"]
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name

    def verify_existing():
        with target.open("rb") as f:
            checked(
                target.stat().st_size == r["bytes"] and digest_stream(f) == r["sha256"],
                "Existing export differs from source SHA",
            )

    if target.exists():
        verify_existing()
    else:
        tmp = None
        try:
            with source_stream(db, key) as src, tempfile.NamedTemporaryFile(
                dir=directory, suffix=".part", delete=False
            ) as out:
                tmp = Path(out.name)
                h = hashlib.sha256()
                size = 0
                while chunk := src.read(CHUNK):
                    out.write(chunk)
                    h.update(chunk)
                    size += len(chunk)
            checked(
                size == r["bytes"] and h.hexdigest() == r["sha256"],
                "Export failed source integrity check",
            )
            try:
                tmp.rename(target)
            except FileExistsError:
                verify_existing()
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    return {"id": key, "path": str(target), "sha256": r["sha256"], "size_bytes": r["bytes"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id", help="exact source ID from /data/sources")
    print(json.dumps(export_to_disk(parser.parse_args().id), ensure_ascii=False))
