"""Bounded real static jobs. Indices stay in their producing ROI's namespace."""

import json
import numpy as np

from .engines import fixture24, static3d
from .engines.face_features import face_scan
from .engines.node_stats import node_stats

KEYS = "DFCVPMIR"
UNAVAILABLE = {
    "W": None,
    "M_matrix": None,
    "completion": None,
    "PV": None,
    "T": None,
    "Tex": None,
    "WI": None,
}


def build_24(config, assets, out, emit):
    with np.load(assets["raw_roi24"], allow_pickle=False) as data:
        raw = {key: data[key] for key in KEYS}
    labels, nodes, edges, omitted, metrics = fixture24.build(raw)
    # The original 2D reference returns mixed edge order. Only the packed feature
    # table is grouped by kind, using the same full/ROI convention as the 3D engine.
    ordered = [e for k in ("flow", "exchange") for e in edges if e["edge_type"] == k]
    pairs = np.array(
        [
            [e["src_id"], e["dst_id"], e["face_count_axis_0"], e["face_count_axis_1"], 0]
            for e in ordered
        ],
        dtype="i4",
    )
    centers = np.array([[n["il_mean"] - 605, n["xl_mean"] - 610, 0] for n in nodes])
    features = face_scan(
        labels[:, :, None], centers, pairs, arrays={k: v[:, :, None] for k, v in raw.items()}
    )
    lookup = np.array([0] + [{"C": 1, "F": 2, "M": 3}[n["node_type"]] for n in nodes], dtype="u1")
    classes = lookup[labels]
    out.npy("labels", "labels.npy", labels)
    out.npy("classification", "classes.npy", classes)
    out.csv("nodes", "nodes.csv", nodes)
    out.csv("edges", "edges.csv", edges)
    features.update(
        node_ids=pairs[:, :2], attributes=np.array(list(KEYS)), n_flow=metrics["edge_counts"]["flow"]
    )
    out.npz("interface_features", "interface_features.npz", features)
    metrics.update(
        nodes=len(nodes),
        edges=len(edges),
        C=metrics["node_counts"]["C"],
        F=metrics["node_counts"]["F"],
        M_vug=metrics["node_counts"]["M"],
        flow=metrics["edge_counts"]["flow"],
        exchange=metrics["edge_counts"]["exchange"],
        shape=list(labels.shape),
        **UNAVAILABLE,
    )
    out.json(
        "static_summary",
        "static_summary.json",
        {
            "metrics": metrics,
            "axis_order": ["IL", "XL"],
            "native_bounds_half_open": [[605, 629], [610, 634]],
            "reference_k": 204,
            "fault_native_k": 208,
            "block_origin": "local ROI",
            "fracture_block_size": [8, 8],
            "zero_label": "unassigned",
            "types": {"1": "cave", "2": "channel", "3": "vug"},
            "omitted_contacts": omitted,
            "field_gate": False,
            "edge_ids": "per kind 1-based in increasing (src,dst) order; interface table flow then exchange",
            "porosity": "raw integral in source scale; physical volume unknown",
        },
    )
    return metrics


def build_3d(config, assets, out, emit):
    registration = json.loads(assets["volume_registration"].read_text(encoding="utf-8"))
    roi = config["roi"]
    block = config["block"]
    bounds = registration["windows"][roi]
    origin = np.array([a for a, _ in bounds])
    base = origin + registration["reference_origin"]
    with np.load(assets["aligned_volumes"], allow_pickle=False) as data:
        raw = {key: data[f"{roi}_{key}"] for key in KEYS}
    thresholds = {
        "mode": config["classification_mode"],
        "f_high": config["f_high"],
        "d_high": 0.25,
        "f_joint": 0.005,
    }
    classes = static3d.classify(raw, thresholds)
    labels, types = static3d.label_objects(classes, origin, block, 16)
    grouped = static3d.collect_edges(labels, types, 16)
    n, porosity, centers, low, high, sums, counts = node_stats(labels, types, bounds, raw, 16, True)
    comp, sizes, _ = static3d.components(types, grouped, n)
    edges = {kind: np.column_stack(columns) for kind, columns in grouped.items()}
    if len(edges["omitted_mm"]):
        raise ValueError("Unexpected M–M contacts in the frozen real ROI input")
    all_edges = np.vstack((edges["flow"], edges["exchange"]))
    features = face_scan(labels, centers - base, all_edges, arrays=raw)
    features.update(
        node_ids=all_edges[:, :2], n_flow=len(edges["flow"]), attributes=np.array(list(KEYS))
    )
    boundary = ((low == base) | (high == base + np.array(labels.shape) - 1)).any(axis=1)
    nodes = {
        "node_id": np.arange(1, len(types), dtype="i4"),
        "node_type": types[1:],
        "n_voxels": n[1:],
        "p_raw": porosity[1:],
        "center_il_xl_k": centers,
        "min_il_xl_k": low,
        "max_il_xl_k": high,
        "geom_component": comp,
        "roi_boundary": boundary,
        "attr_sum": sums[:, 1:],
        "attr_count": counts[:, 1:],
        "attributes": np.array(list(KEYS)),
    }
    assigned = int(n.sum())
    unassigned_sum = float(raw["P"][labels == 0].sum(dtype="f8"))
    if not np.isclose(
        porosity.sum() + unassigned_sum, raw["P"].sum(dtype="f8"), rtol=1e-12, atol=1e-10
    ):
        raise ValueError("Assigned and unassigned raw porosity do not close")
    metrics = dict(
        roi=roi,
        block=block,
        shape=list(labels.shape),
        nodes=len(types) - 1,
        edges=len(all_edges),
        C=int((types == 1).sum()),
        F=int((types == 2).sum()),
        M_vug=int((types == 3).sum()),
        flow=len(edges["flow"]),
        exchange=len(edges["exchange"]),
        assigned_voxels=assigned,
        unassigned_voxels=int(labels.size - assigned),
        components=len(sizes),
        isolated=int((sizes == 1).sum()),
        porosity_sum_assigned=float(porosity.sum()),
        porosity_sum_unassigned=unassigned_sum,
        face_counts=all_edges[:, 2:].sum(0, dtype="i8").tolist(),
        physical_status="index_only",
        **UNAVAILABLE,
    )
    out.npy("labels", "labels.npy", labels)
    out.npy("classification", "classes.npy", classes)
    out.npz("nodes", "nodes.npz", nodes)
    out.npz("edges", "edges.npz", edges)
    out.npz("interface_features", "interface_features.npz", features)
    out.json(
        "static_summary",
        "static_summary.json",
        {
            "metrics": metrics,
            "axis_order": ["IL", "XL", "k"],
            "reference_offsets_half_open": bounds,
            "native_origin": base.tolist(),
            "k_positive": "downward sample index",
            "block_origin": "global reference array offset [0,0,0]",
            "thresholds": thresholds,
            "crs": None,
            "registration": registration["combined_source_sha256"],
            "label_zero": "unassigned",
            "types": {"1": "cave", "2": "channel", "3": "vug"},
            "attributes": list(KEYS),
            "edge_ids": "1-based within (ROI, block, kind), ordered src<dst; features flow then exchange",
            "side_features": "raw_sum/valid_count; zero count gives null mean; coverage = valid_count/face_count",
        },
    )
    return metrics
