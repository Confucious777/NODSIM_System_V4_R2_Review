"""Measure the public dispatcher and run source regression checks in a fresh Python process."""

from datetime import datetime, timezone
import io
import json
import platform
import statistics
import time
import unittest

import numpy as np

from .api import ROUTES, dispatch
from .common import KEYS, ROOT, STORE, atomic_json
from .store import current


def memory_snapshot():
    try:
        import psutil
    except ImportError:
        return {"rss_bytes": None, "peak_rss_bytes": None}
    usage = psutil.Process().memory_info()
    return {"rss_bytes": usage.rss, "peak_rss_bytes": getattr(usage, "peak_wset", None)}


def scene_times(views, repeats=7):
    results = {}
    for view in views:
        query = {"view": view}
        warm_wall = []
        encoding = []
        for trial in range(1 + repeats):
            start = time.perf_counter_ns()
            scene = dispatch("/data/scene", query)
            elapsed_ms = (time.perf_counter_ns() - start) / 1e6
            start = time.perf_counter_ns()
            payload = json.dumps(
                scene, separators=(",", ":"), ensure_ascii=False, allow_nan=False
            ).encode("utf8")
            encode_ms = (time.perf_counter_ns() - start) / 1e6
            if trial:
                warm_wall.append(elapsed_ms)
                encoding.append(encode_ms)
            else:
                first_ms = elapsed_ms
        # Windows accounts process CPU in ticks. Average a batch instead of reporting
        # a zero-tick median from individual sub-millisecond calls.
        cpu_calls = 64
        cpu_start = time.process_time_ns()
        for _ in range(cpu_calls):
            dispatch("/data/scene", query)
        cpu_average = (time.process_time_ns() - cpu_start) / (cpu_calls * 1e6)
        results[view] = {
            "model": scene["model"],
            "first_dispatch_ms": round(first_ms, 3),
            "warm_median_dispatch_ms": round(statistics.median(warm_wall), 3),
            "mean_process_cpu_ms_per_dispatch": round(cpu_average, 3),
            "cpu_batch_size": cpu_calls,
            "warm_median_json_encode_ms": round(statistics.median(encoding), 3),
            "json_bytes": len(payload),
            "primitives": scene["counts"]["displayed"],
            "primitive_limit": scene["counts"]["limit"],
        }
    return results


def owned_file_list():
    listing = STORE / "FILES.txt"
    source = ROOT / "datahub"
    files = sorted(
        {
            *source.glob("*.py"),
            *source.glob("*.md"),
            *(p for p in STORE.rglob("*") if p.is_file()),
            listing,
        },
        key=lambda p: p.relative_to(ROOT).as_posix(),
    )
    listing.write_text(
        "Project-relative paths of data-hub source and generated data files\n"
        + "\n".join(p.relative_to(ROOT).as_posix() for p in files)
        + "\n",
        encoding="utf8",
    )
    return len(files)


def measure():
    before = memory_snapshot()
    start = time.perf_counter_ns()
    catalog = dispatch("/data/catalog", {})
    catalog_ms = (time.perf_counter_ns() - start) / 1e6
    db = current()
    scenes = scene_times(catalog["views"])
    memory = memory_snapshot()
    archive_keys = [key for key in db.records if key.startswith("bundle/")]
    local = [m for m in catalog["models"] if m["roi"] != "full"]
    kinds = {
        key: sum(
            record["bytes"]
            for source_id, record in db.records.items()
            if source_id.startswith(key + "/")
        )
        for key in ("segy", "cache")
    }
    complete_vtp = db.model("full__block16")["source"]
    native_deliverable = db.record(complete_vtp)
    results = {
        "tested_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
        },
        "method": "Local Python dispatch in one process. Seven warm trials per view. JSON encoding is timed separately. The OS file cache is uncontrolled.",
        "generation": catalog["generation"],
        "owned_routes": sorted(ROUTES),
        "source_count": len(db.records),
        "archive_sha256": {k: db.record(k)["sha256"] for k in archive_keys},
        "native_segy_assets": sum(db.present("segy/" + k) for k in KEYS),
        "native_cache_assets": sum(db.present("cache/" + k) for k in KEYS),
        "native_source_bytes": kinds,
        "native_samples": sum(a["metadata"]["sample_total"] for a in db.attrs.values()),
        "models": {m["id"]: m["counts"] for m in catalog["models"]},
        "roi_shared_faces_verified": sum(m["counts"]["faces"] for m in local),
        "roi_edges_verified": sum(m["counts"]["edges"] for m in local),
        "roi_label_cells_verified": sum(int(np.prod(m["shape"])) for m in local),
        "dynamic_runs": len(catalog["dynamic"]),
        "dynamic_frames": sum(len(d["times"]) for d in catalog["dynamic"]),
        "tables": {
            name: dispatch(
                "/data/series" if name in ("history", "well") else "/data/measurements",
                {"name": name, "limit": "1"},
            )["total"]
            for name in ("history", "well", "schur", "comparison", "errors", "face_checks")
        },
        "vtp": {
            "source": complete_vtp,
            "bytes": native_deliverable["bytes"],
            "sha256": native_deliverable["sha256"],
        },
        "index_files": sum(p.is_file() for p in db.path.rglob("*")),
        "index_bytes": sum(p.stat().st_size for p in db.path.rglob("*") if p.is_file()),
        "first_catalog_ms": round(catalog_ms, 3),
        "memory_before_catalog": before,
        "memory_after_scenes": memory,
        "scenes": scenes,
    }
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        ["datahub.test_datahub", "datahub.test_evidence"]
    )
    audit = io.StringIO()
    start = time.perf_counter()
    verification = unittest.TextTestRunner(stream=audit, verbosity=2).run(suite)
    results["tests"] = {
        "count": verification.testsRun,
        "failures": len(verification.failures),
        "errors": len(verification.errors),
        "skipped": len(verification.skipped),
        "elapsed_s": round(time.perf_counter() - start, 3),
        "log": audit.getvalue(),
    }
    atomic_json(STORE / "measurements.json", results)
    owned_file_list()
    if not verification.wasSuccessful():
        raise RuntimeError(audit.getvalue())
    return results


if __name__ == "__main__":
    report = measure()
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "index_bytes",
                    "roi_shared_faces_verified",
                    "first_catalog_ms",
                    "memory_after_scenes",
                    "scenes",
                    "tests",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )
