"""Build a portable, memory-mapped index from the stamped delivery and optional local originals."""

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

import numpy as np

from .common import (
    AXES,
    KEYS,
    MODELS,
    NAMES,
    REFERENCE,
    ROIS,
    ROOT,
    STORE,
    archive_path,
    atomic_json,
    checked,
    prefix,
    table,
)
from .inventory import inventory

FORMAT = 1
TABLES = {
    "history": ("legacy", "06_solver_tests/synthetic_history.csv"),
    "well": ("increment", "results/合成井控切换.csv"),
    "comparison": ("increment", "results/同址单相对照.csv"),
    "errors": ("increment", "results/贯通工况方法汇总.csv"),
    "schur": ("increment", "results/块内压力修正核验.csv"),
    "conservation": ("increment", "results/节点守恒投影.csv"),
    "face_checks": ("increment", "results/独立界面逐点回查.csv"),
    "object_traces": ("legacy", "03_static_network/object_trace_examples.csv"),
    "candidates": ("legacy", "04_candidates/candidate_metrics.csv"),
    "raw_samples": ("legacy", "01_data_audit/全部原始样本160条.csv"),
    "figures": ("legacy", "08_figures/figure_manifest.csv"),
}


def save(directory, key, data):
    np.save(directory / (key + ".npy"), np.ascontiguousarray(data), allow_pickle=False)


def vt_array(piece, xpath):
    e = piece.find(xpath)
    checked(e is not None, "Missing VTP array " + xpath)
    raw = base64.b64decode(e.text)
    checked(
        e.get("format") == "binary" and len(raw) == 4 + struct.unpack_from("<I", raw)[0],
        "Invalid VTP payload",
    )
    dtype = {"UInt8": "u1", "Int32": "<i4", "Float64": "<f8"}[e.get("type")]
    values = np.frombuffer(raw, offset=4, dtype=dtype)
    components = int(e.get("NumberOfComponents", "1"))
    return values.reshape(-1, components) if components > 1 else values


def index_model(z, records, dest, model):
    pre = prefix(model)
    d = dest / model
    d.mkdir()
    metric = json.loads(z.read(pre + "metrics.json"))
    cfg = json.loads(z.read(pre + "config.json"))
    bounds = np.array(cfg["bounds"])
    shape = tuple(bounds[:, 1] - bounds[:, 0])
    origin = REFERENCE + bounds[:, 0]
    # Use original 1-based endpoint rows; VTK cell connectivity uses 0-based render indices.
    with np.load(io.BytesIO(z.read(pre + "edges.npz"))) as f:
        nf = len(f["flow"])
        e = np.concatenate((f["flow"], f["exchange"]))
        checked(f["omitted_mm"].size == 0, "Unmodelled omitted edges")
    piece = ET.fromstring(z.read(pre + "network.vtp")).find(".//Piece")
    xyz = vt_array(piece, "Points/DataArray")
    n = len(xyz)
    ids = vt_array(piece, "PointData/DataArray[@Name='id']")
    ty = vt_array(piece, "PointData/DataArray[@Name='type_C1_F2_vug3_matrix4']")
    vox = vt_array(piece, "PointData/DataArray[@Name='voxel_count']")
    comp = vt_array(piece, "PointData/DataArray[@Name='geometric_component_id']")
    lines = vt_array(piece, "Lines/DataArray[@Name='connectivity']").reshape(-1, 2)
    counts = vt_array(piece, "CellData/DataArray[@Name='face_count_IL_XL_k']")
    cellkind = vt_array(piece, "CellData/DataArray[@Name='type_vertex0_flow1_exchange2']")
    checked(
        np.array_equal(ids, np.arange(1, n + 1)) and np.isfinite(xyz).all() and (vox > 0).all(),
        "Bad VTP vertices",
    )
    checked(
        np.array_equal(lines, e[:, :2] - 1) and np.array_equal(counts[n:], e[:, 2:]),
        "VTP/edge row mismatch",
    )
    checked(
        np.all(cellkind[:n] == 0)
        and np.all(cellkind[n : n + nf] == 1)
        and np.all(cellkind[n + nf :] == 2),
        "VTP cell kind mismatch",
    )
    checked(
        np.all(e[:, 0] < e[:, 1])
        and (e[:, :2] > 0).all()
        and (e[:, :2] <= n).all()
        and (e[:, 2:] >= 0).all()
        and (e[:, 2:].sum(1) > 0).all(),
        "Invalid edge values",
    )
    checked(
        np.all((ty >= 1) & (ty <= 4))
        and np.all(ty[e[:nf, :2] - 1] <= 2)
        and np.all((ty[e[nf:, :2] - 1] >= 3).sum(1) == 1),
        "Edge endpoints violate node kinds",
    )
    checked(
        np.unique(e[:, 0].astype("i8") * (n + 1) + e[:, 1]).size == len(e),
        "Duplicate endpoint pair",
    )
    del piece, counts, lines, cellkind
    save(d, "xyz", xyz)
    save(d, "type", ty)
    save(d, "voxels", vox)
    save(d, "component", comp)
    save(d, "edges", e)
    # A CSR incidence list makes paging all neighbors independent of graph size.
    endpoints = e[:, :2].ravel() - 1
    order = np.argsort(endpoints, kind="stable")
    save(d, "incidence", (order // 2).astype("i4"))
    degree = np.bincount(endpoints, minlength=n)
    save(d, "indptr", np.r_[0, degree.cumsum()].astype("i4"))
    for code in (1, 2, 3, 4):
        save(d, "type" + str(code), np.flatnonzero(ty == code).astype("i4"))
    has_local = model.startswith("full__")
    nodesource = "native/" + model + "/nodes.npz" if has_local else "legacy/" + pre + "nodes.npz"
    if nodesource in records:
        raw = (
            ROOT.parent / records[nodesource]["path"]
            if has_local
            else io.BytesIO(z.read(pre + "nodes.npz"))
        )
        with np.load(raw, allow_pickle=False) as nd:
            checked(
                np.array_equal(nd["node_type"], ty)
                and np.array_equal(nd["n_voxels"], vox)
                and np.array_equal(nd["geom_component"], comp)
                and np.allclose(nd["center_il_xl_k"][:, [1, 0, 2]], xyz, rtol=0, atol=1.0e-10),
                "Native/VTP node identity mismatch: " + model,
            )
            for name in (
                "p_raw",
                "attr_sum",
                "attr_count",
                "min_il_xl_k",
                "max_il_xl_k",
                "roi_boundary",
            ):
                value = nd[name]
                checked(np.isfinite(value).all(), "Nonfinite node evidence: " + name)
                if name in ("attr_count", "min_il_xl_k", "max_il_xl_k"):
                    checked(
                        value.min() >= 0 and value.max() <= np.iinfo("i4").max,
                        "Node integer overflow",
                    )
                    value = value.astype("i4")
                save(d, name, value)
    else:
        nodesource = None
    labels = {}
    for key in ("labels", "classes"):
        source = ("native/" + model + "/" if has_local else "legacy/" + pre) + key + ".npy"
        if source in records:
            if has_local:
                labels[key] = np.load(
                    ROOT.parent / records[source]["path"], mmap_mode="r", allow_pickle=False
                )
            else:
                (d / (key + ".npy")).write_bytes(z.read(pre + key + ".npy"))
                labels[key] = np.load(d / (key + ".npy"), mmap_mode="r", allow_pickle=False)
            checked(labels[key].shape == shape, "Label grid bounds mismatch")
    if "labels" in labels:
        ownership = np.zeros(n + 1, dtype="i8")
        lut = np.r_[np.uint8(0), ty]
        for start in range(0, shape[0], 8):
            slab = labels["labels"][start : start + 8]
            checked(slab.min() >= 0 and slab.max() <= n, "Label outside model")
            occupied = slab[slab != 0]
            ownership += np.bincount(occupied, minlength=n + 1)
            if "classes" in labels:
                checked(
                    np.array_equal(labels["classes"][start : start + 8], lut[slab]),
                    "Class/owner mismatch: " + model,
                )
        checked(np.array_equal(ownership[1:], vox), "Owner counts differ from graph: " + model)
    node_counts = {NAMES[i]: int((ty == i).sum()) for i in (1, 2, 3)}
    counts = dict(
        nodes=n,
        edges=len(e),
        flow=nf,
        exchange=len(e) - nf,
        assigned=int(vox.sum()),
        faces=int(e[:, 2:].sum()),
        components=metric["components"],
        isolated=int((degree == 0).sum()),
        W=None,
        M_matrix=None,
        **node_counts,
    )
    checked(
        counts["assigned"] == metric["assigned"] and counts["isolated"] == metric["isolated_nodes"],
        "Static metric mismatch",
    )
    return {
        "id": model,
        "roi": model.split("__")[0],
        "block": cfg["config"]["block"],
        "counts": counts,
        "bounds": bounds.tolist(),
        "origin": origin.tolist(),
        "shape": list(map(int, shape)),
        "source": "legacy/" + pre + "network.vtp",
        "edges_source": "legacy/" + pre + "edges.npz",
        "node_source": nodesource,
        "labels": list(labels),
        "metrics": metric,
        "config": cfg,
    }


def seismic_index(z, dest, records):
    by_attr = {}
    audited = json.loads(z.read("01_data_audit/grid_metadata.json"))
    provenance = json.loads(z.read("01_data_audit/input_provenance.json"))["sources"]
    for key, m in zip(KEYS, audited, strict=True):
        d = dest / key
        d.mkdir()
        pre = "01_data_audit/原始剖面与道头/" + m["folder"] + "/"
        with np.load(io.BytesIO(z.read(pre + "slices_raw.npz"))) as planes:
            fixed = dict(
                zip(
                    AXES,
                    [
                        m["inline_min"] + int(planes["inline_index_0"]),
                        m["crossline_min"] + int(planes["crossline_index_0"]),
                        int(planes["sample_index_0"]),
                    ],
                )
            )
            for axis in AXES:
                a = planes[axis]
                compact = a.astype("f8" if key == "M" else "f4")
                checked(np.array_equal(compact, a, equal_nan=True), "Lossy fixed plane conversion")
                save(d, axis, compact)
        hist = table(z.read(pre + "histogram_bins_counts.csv"))["rows"]
        checked(
            sum(row["count"] for row in hist) == m["sample_total"] - m["counts"]["nonfinite"],
            "Histogram population differs",
        )
        atomic_json(d / "hist.json", hist)
        stats = m["stats"]
        high = stats["P99"] if stats["P99"] > 0 else stats["max"]
        by_attr[key] = {
            "id": key,
            "name": m["filename"],
            "filename": m["filename"],
            "shape": m["shape"],
            "origin": [m["inline_min"], m["crossline_min"], 0],
            "fixed": fixed,
            "stats": stats,
            "counts": m["counts"],
            "metadata": m,
            "range": [max(0.0, stats["min"]), high],
            "source": "legacy/" + pre + "slices_raw.npz",
            "hist_source": "legacy/" + pre + "histogram_bins_counts.csv",
            "native_sha256": m["file_sha256"],
            "cache_dtype": provenance[key]["dtype"],
            "native_sources": [k for k in ("cache/" + key, "segy/" + key) if k in records],
        }
    return by_attr


def build_index(dest, records):
    with zipfile.ZipFile(archive_path("legacy")) as z, zipfile.ZipFile(
        archive_path("increment")
    ) as w:
        attrs = seismic_index(z, dest, records)
        models = {model: index_model(z, records, dest, model) for model in MODELS}
        d = dest / "interfaces"
        d.mkdir()
        source = "results/全区接触面属性.npz"
        model = models["full__block16"]
        e = np.load(dest / model["id"] / "edges.npy", mmap_mode="r")
        with np.load(io.BytesIO(w.read(source))) as f:
            checked(
                int(f["n_flow"]) == model["counts"]["flow"]
                and np.array_equal(f["node_ids"], e[:, :2])
                and np.array_equal(f["faces"], e[:, 2:])
                and "".join(f["attributes"]) == KEYS,
                "Interface attribute alignment failed",
            )
            cnt = f["valid_count"]
            sus = f["suspect_count"]
            faces = e[:, 2:].sum(1)
            checked(
                cnt.shape == (8, len(e), 2)
                and sus.shape == cnt.shape
                and np.all(cnt >= 0)
                and np.all(sus >= 0)
                and np.all(cnt + sus <= faces[None, :, None]),
                "Invalid interface coverage",
            )
            for key in (
                "g_facecount_unit",
                "g_halfdistance_unit",
                "raw_sum",
                "valid_count",
                "suspect_count",
            ):
                a = f[key]
                checked(np.isfinite(a).all(), "Nonfinite interface aggregate")
                save(d, key, a)
        dynamic = []
        for roi in ROIS:
            model = roi + "__block16"
            graph = models[model]
            edges = np.load(dest / model / "edges.npy", mmap_mode="r")
            for case in ("steady", "transient"):
                source = f"results/{roi}_{case}_压力与边通量.npz"
                d = dest / (roi + "_" + case)
                d.mkdir()
                with np.load(io.BytesIO(w.read(source))) as f:
                    p, q, t = f["node_pressure_star"], f["edge_flux_star"], f["times"]
                    checked(
                        np.array_equal(edges[:, :2], f["edge_endpoints"])
                        and int(f["n_flow"]) == graph["counts"]["flow"],
                        "Dynamic edge order mismatch",
                    )
                    checked(
                        p.shape == (len(t), graph["counts"]["nodes"])
                        and q.shape == (len(t), len(edges))
                        and all(np.isfinite(a).all() for a in (p, q, t)),
                        "Invalid dynamic frame",
                    )
                    save(d, "p", p)
                    save(d, "q", q)
                    qmax = float(np.abs(q).max())
                    dynamic.append(
                        {
                            "model": model,
                            "roi": roi,
                            "case": case,
                            "times": t.tolist(),
                            "p_range": [float(p.min()), float(p.max())],
                            "q_range": [-qmax, qmax],
                            "source": "increment/" + source,
                        }
                    )
        tbl = dest / "tables"
        tbl.mkdir()
        for key, (group, member) in TABLES.items():
            tab = table((z if group == "legacy" else w).read(member))
            tab["source"] = group + "/" + member
            atomic_json(tbl / (key + ".json"), tab)
        examples = table(z.read("03_static_network/object_trace_examples.csv"))["rows"]
        g = models["fault_track__block16"]
        d = dest / g["id"]
        edges = np.load(d / "edges.npy")
        vox = np.load(d / "voxels.npy")
        nf = g["counts"]["flow"]
        contacts = {}
        for kind, subset in [("flow", edges[:nf]), ("exchange", edges[nf:])]:
            sizes = vox[subset[:, :2] - 1].sum(1)
            nfcs = subset[:, 2:].sum(1)
            pick = np.flatnonzero((sizes < 2500) & (sizes > 100) & (nfcs > 5))
            idx = int(pick[nfcs[pick].argmax()])
            contacts[kind] = {"model": g["id"], "edge": f"{kind}:{idx+1}"}
        return {
            "models": models,
            "attributes": attrs,
            "dynamic": dynamic,
            "gate": json.loads(z.read("05_physics/physical_gate.json")),
            "history_summary": json.loads(z.read("06_solver_tests/synthetic_history_summary.json")),
            "mapping": json.loads(z.read("01_data_audit/mapping_audit.json")),
            "classification": json.loads(z.read("02_classification/classification_manifest.json")),
            "examples": {"traces": examples, "contacts": contacts},
            "records": records,
        }


def build(refresh_native=False):
    start = time.perf_counter()
    STORE.mkdir(parents=True, exist_ok=True)
    records = inventory(refresh_native)
    fingerprint = hashlib.sha256(
        json.dumps(
            [FORMAT, [(k, r["sha256"], r.get("stamp")) for k, r in sorted(records.items())]],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    target = STORE / ("g-" + fingerprint[:16])
    created = False
    if not target.is_dir():
        with tempfile.TemporaryDirectory(prefix="build-", dir=STORE) as temp:
            stage = Path(temp) / "index"
            stage.mkdir()
            meta = build_index(stage, records)
            meta["fingerprint"] = fingerprint
            atomic_json(stage / "meta.json", meta)
            try:
                stage.rename(target)
                created = True
            except OSError:
                if not (target / "meta.json").is_file():
                    raise
    from .local_index import ensure_local_index

    ensure_local_index(target)
    atomic_json(
        STORE / "current.json",
        {"generation": target.name, "fingerprint": fingerprint, "format": FORMAT},
    )
    return {
        "generation": target.name,
        "built": created,
        "sources": len(records),
        "elapsed_s": round(time.perf_counter() - start, 3),
        "index_bytes": sum(p.stat().st_size for p in target.rglob("*") if p.is_file()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rehash-native",
        action="store_true",
        help="stream all local native SHA-256 checks even with unchanged timestamps",
    )
    print(json.dumps(build(parser.parse_args().rehash_native), ensure_ascii=False))
