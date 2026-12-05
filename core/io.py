"""Manifest-safe file writers and immutable, local asset resolution."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path

from .registry import ASSETS, ROOT


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def native(obj):
    if hasattr(obj, "tolist"):
        return obj.tolist()
    raise TypeError(f"Cannot serialize {type(obj).__name__}")


def text_json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2, default=native) + "\n"


def read_json(path):
    def strict_pairs(pairs):
        data = dict(pairs)
        if len(pairs) != len(data):
            raise ValueError("Duplicate JSON object key")
        return data

    def nonfinite(token):
        raise ValueError("Nonfinite numbers are invalid JSON: " + token)

    def finite_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("JSON number exceeds finite machine range")
        return value

    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        parse_float=finite_float,
        parse_constant=nonfinite,
        object_pairs_hook=strict_pairs,
    )


def member_npz(archive, member):
    import numpy as np

    with np.load(io.BytesIO(archive.read(member)), allow_pickle=False) as data:
        return {k: data[k] for k in data.files}


def member_npy(archive, member):
    import numpy as np

    return np.load(io.BytesIO(archive.read(member)), allow_pickle=False)


class JobIssue(Exception):
    def __init__(self, code, message, exit_code, required=()):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.required = required


def resolve_inputs(engine, supplied):
    expected = {(role, ASSETS[role]["sha256"]) for role in engine.roles}
    if supplied:
        identities = {(s["role"], s["sha256"]) for s in supplied}
        if (
            identities != expected
            or len(supplied) != len(expected)
            or len({s["asset_id"] for s in supplied}) != len(expected)
        ):
            raise JobIssue(
                "INPUT_BINDING",
                "Declared input roles and digests must match this engine’s complete sample.",
                3,
                engine.roles,
            )
    pins = []
    paths = {}
    for role in engine.roles:
        record = ASSETS[role]
        path = (ROOT / record["path"]).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            raise JobIssue("MISSING_ASSET", f"Missing immutable input {role}", 3, [role])
        if path.stat().st_size != record["size_bytes"] or sha256(path) != record["sha256"]:
            raise JobIssue("ASSET_INTEGRITY", f"SHA-256 or byte count mismatch for {role}", 1, [role])
        pin = next((s for s in supplied if s["role"] == role), record)
        pins.append(
            {
                **{k: pin[k] for k in ("role", "sha256", "asset_id")},
                "source": record["path"],
                "size_bytes": record["size_bytes"],
                "canonical_asset_id": record["asset_id"],
            }
        )
        paths[role] = path
    return paths, pins


class Output:
    def __init__(self, directory, kind):
        self.directory = directory
        self.kind = kind
        self.domain = "native_index" if kind == "real_index" else "synthetic_case"
        self.artifacts = []

    def register(self, role, name, units=None, *, coordinate_domain=None):
        path = self.directory / name
        if path.parent != self.directory or not path.is_file() or path.stat().st_size == 0:
            raise ValueError("Missing or invalid artifact: " + name)
        self.artifacts.append(
            {
                "role": role,
                "relative_path": name,
                "sha256": sha256(path),
                "size_bytes": path.stat().st_size,
                "data_kind": self.kind,
                "units": units,
                "coordinate_domain": coordinate_domain or self.domain,
            }
        )

    def json(self, role, name, data, units=None):
        (self.directory / name).write_text(text_json(data), encoding="utf-8")
        self.register(role, name, units)

    def csv(self, role, name, rows, units=None):
        with (self.directory / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        self.register(role, name, units)

    def npz(self, role, name, data, units=None):
        import numpy as np

        np.savez_compressed(self.directory / name, **data)
        self.register(role, name, units)

    def npy(self, role, name, data, units=None):
        import numpy as np

        np.save(self.directory / name, data, allow_pickle=False)
        self.register(role, name, units)
