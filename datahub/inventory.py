"""Stream source SHA-256 once at import. Reuse an unchanged read-only file's receipt."""

from pathlib import Path
import hashlib
import json
import zipfile

import numpy as np

from .common import ARCHIVES, HANDOFF, KEYS, ROOT, STORE, archive_path, atomic_json, checked, prefix

CHUNK = 4 * 1024**2


def digest_stream(f):
    h = hashlib.sha256()
    while chunk := f.read(CHUNK):
        h.update(chunk)
    return h.hexdigest()


def stamp(path):
    s = path.stat()
    return [s.st_size, s.st_mtime_ns]


def file_record(path, previous=None, expected=None, cache=None):
    start = stamp(path)
    relative = path.relative_to(ROOT.parent).as_posix()
    if (
        previous
        and previous.get("path") == relative
        and previous["stamp"] == start
        and previous.get("expected_sha256") == expected
        and previous.get("expected_payload_sha256") == cache
    ):
        return previous
    with path.open("rb") as f:
        payload = None
        if cache:
            # Original cache manifest hashes the .npy payload, excluding its variable-length header.
            mapped = np.load(path, mmap_mode="r", allow_pickle=False)
            header = f.read(mapped.offset)
            del mapped
            whole = hashlib.sha256(header)
            payload = hashlib.sha256()
            while block := f.read(CHUNK):
                whole.update(block)
                payload.update(block)
            sha = whole.hexdigest()
            checked(
                payload.hexdigest() == cache,
                "Native cache payload differs from audited source: " + path.name,
            )
        else:
            sha = digest_stream(f)
    checked(stamp(path) == start, "Source changed during verification: " + path.name)
    checked(expected is None or sha == expected, "Source SHA mismatch: " + path.name)
    return {
        "path": relative,
        "stamp": start,
        "bytes": start[0],
        "sha256": sha,
        "expected_sha256": expected,
        "expected_payload_sha256": cache,
        "storage": "disk",
        "name": path.name,
    }


def native_inventory(refresh=False):
    receipt = STORE / "native-receipts.json"
    old = json.loads(receipt.read_bytes()) if receipt.is_file() and not refresh else {}
    result = {}
    with zipfile.ZipFile(archive_path("legacy")) as z:
        grid = json.loads(z.read("01_data_audit/grid_metadata.json"))
        frozen = json.loads(z.read("01_data_audit/input_provenance.json"))["sources"]
    parent = ROOT.parent

    def register(key, path, **kwargs):
        if path.is_file():
            result[key] = file_record(path, old.get(key), **kwargs)

    for key, m in zip(KEYS, grid, strict=True):
        src = frozen[key]
        checked(
            src["source_sha256"] == m["file_sha256"] and src["shape"] == m["shape"],
            "Conflicting native metadata",
        )
        cache_name = Path(src["array"]).name
        register(
            "segy/" + key, parent / "英买2地震解释资料" / m["filename"], expected=m["file_sha256"]
        )
        register(
            "cache/" + key,
            parent / "地震属性快速缓存" / "主数组" / cache_name,
            cache=src["array_data_sha256"],
        )
    for model in ("full__baseline", "full__block16"):
        p = parent / "Seismic_NODSIM_V1.3_交付" / prefix(model)
        for name in ("nodes.npz", "labels.npy", "classes.npy"):
            register("native/" + model + "/" + name, p / name)
    atomic_json(receipt, result)
    return result


def inventory(refresh_native=False):
    official = json.loads((HANDOFF / "SHA256_manifest.json").read_bytes())
    records = {}
    for group in ARCHIVES:
        path = archive_path(group)
        rec = file_record(path, expected=official[path.relative_to(HANDOFF).as_posix()])
        records["bundle/" + group] = rec
        with zipfile.ZipFile(path) as z:
            manifest_name = {"increment": "交付哈希.json", "audit": "交付文件哈希.json"}.get(group)
            expected = json.loads(z.read(manifest_name)) if manifest_name else {}
            if isinstance(expected, list):
                expected = {entry["path"]: entry["sha256"] for entry in expected}
            for i in z.infolist():
                if i.is_dir():
                    continue
                with z.open(i) as f:
                    sha = digest_stream(f)  # ZipExtFile also checks the member CRC at EOF.
                ref = expected.get(i.filename)
                if isinstance(ref, str):
                    checked(sha == ref, "Member SHA mismatch: " + i.filename)
                key = group + "/" + i.filename
                checked(key not in records, "Duplicate archive member: " + key)
                records[key] = {
                    "storage": "zip",
                    "archive": "bundle/" + group,
                    "member": i.filename,
                    "bytes": i.file_size,
                    "sha256": sha,
                    "crc32": f"{i.CRC:08x}",
                    "name": Path(i.filename).name,
                }
            if expected:
                checked(
                    set(expected) <= set(z.namelist()), "Missing member in delivery hash manifest"
                )
    records.update(native_inventory(refresh=refresh_native))
    return records


if __name__ == "__main__":
    print("Verified local source files:", len(native_inventory()))
