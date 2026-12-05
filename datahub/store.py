"""Read immutable index generations and registered original byte ranges."""

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re
import zipfile

import numpy as np

from .common import ARCHIVES, MAX_RANGE, MODELS, ROOT, STORE, archive_path, checked, integer
from .inventory import stamp


@lru_cache(maxsize=384)
def mapped(path):
    return np.load(path, mmap_mode="r", allow_pickle=False)


@lru_cache(maxsize=96)
def read_json(path):
    return json.loads(path.read_bytes())


class Store:
    def __init__(self, path):
        self.path = path
        self.meta = read_json(path / "meta.json")
        self.records = self.meta["records"]
        self.models = self.meta["models"]
        self.attrs = self.meta["attributes"]

    def array(self, group, key):
        # Only internal, enumerated group and field names may reach this method.
        return mapped(self.path / group / (key + ".npy"))

    def model(self, name):
        checked(name in MODELS, "Unknown model namespace")
        return self.models[name]

    def record(self, key):
        checked(key in self.records, "Unknown registered source ID")
        return self.records[key]

    def disk(self, key):
        record = self.record(key)
        checked(record["storage"] == "disk", "Source is an archive member")
        if key.startswith("bundle/"):
            path = archive_path(key.split("/")[1])
        else:
            relative = Path(record["path"])
            roots = [ROOT.parent]
            local_config = ROOT / "datasets" / "datahub-source-root.json"
            if local_config.is_file():
                try:
                    document = read_json(local_config)
                except (OSError, ValueError):
                    document = None
                root = document.get("source_root") if isinstance(document, dict) else None
                if isinstance(root, str) and Path(root).is_absolute():
                    roots.append(Path(root).resolve())
            for root in roots:
                candidate = (root / relative).resolve()
                if candidate.is_relative_to(root) and candidate.is_file() and stamp(candidate) == record["stamp"]:
                    return candidate
            raise ValueError("Source missing or changed since SHA verification: " + key)
        checked(
            path.is_file() and stamp(path) == record["stamp"],
            "Source missing or changed since SHA verification: " + key,
        )
        return path

    def present(self, key):
        if key not in self.records:
            return False
        try:
            self.disk(key)
            return True
        except ValueError:
            return False

    def describe(self, key):
        r = self.record(key)
        return {
            "id": key,
            "size_bytes": r["bytes"],
            **{k: v for k, v in r.items() if k not in ("path", "stamp")},
            "available": self.present(r.get("archive", key)),
        }

    def export(self, key, offset=None, length=None, whole=False):
        rec = self.record(key)
        size = rec["bytes"]
        start = integer(offset or 0, "offset", 0, size)
        if length is None:
            checked(
                whole or size - start <= MAX_RANGE,
                "Large source: supply byte offset and length (maximum 8 MiB)",
            )
            count = size - start
        else:
            count = min(integer(length, "length", 1, MAX_RANGE), size - start)
        if rec["storage"] == "disk":
            with self.disk(key).open("rb") as f:
                f.seek(start)
                raw = f.read(count)
            self.disk(key)
        else:
            with zipfile.ZipFile(self.disk(rec["archive"])) as z, z.open(rec["member"]) as f:
                if start:
                    f.seek(start)
                raw = f.read(count)
            self.disk(rec["archive"])
        checked(len(raw) == count, "Incomplete source read")
        mime = {
            ".csv": "text/csv; charset=utf-8",
            ".json": "application/json",
            ".vtp": "application/vnd.vtk",
            ".npz": "application/octet-stream",
            ".zip": "application/zip",
            ".png": "image/png",
        }.get(Path(rec["name"]).suffix.lower(), "application/octet-stream")
        return raw, mime

    def catalog(self):
        attrs = []
        for a in self.attrs.values():
            item = {k: deepcopy(v) for k, v in a.items() if k != "metadata"}
            item["available_sources"] = [k for k in a["native_sources"] if self.present(k)]
            item["arbitrary"] = bool(item["available_sources"])
            attrs.append(item)
        return {
            "version": 1,
            "generation": self.meta["fingerprint"],
            "domain": "native_index",
            "xyz_order": ["XL", "IL", "k"],
            "k_positive": "down",
            "units": {"xy": None, "k": None},
            "counts": dict(self.models["full__block16"]["counts"]),
            "views": ["network", "seismic", "units", "contacts", "dynamic", "fine", "coarse"],
            "attributes": attrs,
            "models": [
                {k: deepcopy(v) for k, v in m.items() if k not in ("metrics", "config")}
                for m in self.models.values()
            ],
            "rois": ["central", "fault_track", "cave_peak"],
            "sources": [self.describe("bundle/" + k) for k in ARCHIVES],
            "source_count": len(self.records),
            "examples": deepcopy(self.meta["examples"]),
            "series": ["history", "well"],
            "dynamic": deepcopy(self.meta["dynamic"]),
            "gate": deepcopy(self.meta["gate"]),
        }

    def sources(self, q):
        if "id" in q:
            return self.describe(q["id"])
        keys = [
            key
            for key in self.records
            if key.startswith(q.get("prefix", ""))
            and q.get("search", "").casefold() in key.casefold()
        ]
        offset = integer(q.get("offset", 0), "offset", 0, 2**31 - 1)
        limit = integer(q.get("limit", 50), "limit", 1, 500)
        return {
            "total": len(keys),
            "offset": offset,
            "limit": limit,
            "items": [self.describe(key) for key in keys[offset : offset + limit]],
        }


@lru_cache(maxsize=2)
def generation(name):
    checked(re.fullmatch(r"g-[a-f0-9]{16}", name) is not None, "Malformed generation ID")
    return Store(STORE / name)


def current():
    pointer = STORE / "current.json"
    checked(
        pointer.is_file(),
        "Data index unavailable. Run python -m datahub.build in the project directory.",
    )
    return generation(json.loads(pointer.read_bytes())["generation"])
