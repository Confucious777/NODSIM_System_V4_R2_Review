"""Matrix-free single-phase ROI command and its same-grid fine-reference trial."""

import json
from time import perf_counter
import zipfile

import numpy as np

from .engines.fine_flow import fine_grid, solve
from .engines.schur import trace_solve
from .io import member_npy, member_npz

STAR = {
    "node_pressure_star": "dimensionless p*",
    "edge_flux_star": "dimensionless q*",
    "times": "dimensionless t*",
}


def run_roi(config, assets, out, emit):
    return _solve(config, assets, out, emit, compare=False)


def compare_schur(config, assets, out, emit):
    return _solve(config, assets, out, emit, compare=True)


def _solve(config, assets, out, emit, *, compare):
    block = config["block"]
    roi = config["roi"]
    suffix = "baseline" if block == 8 else "block16"
    namespace = f"{roi}__{suffix}"
    base = f"04_candidates/{namespace}/"
    with zipfile.ZipFile(assets["legacy_v13_archive"]) as archive:
        labels = member_npy(archive, base + "labels.npy")
        data = member_npz(archive, base + "nodes.npz")
        grouped = member_npz(archive, base + "edges.npz")
        settings = json.loads(archive.read(base + "config.json"))
    types = data["node_type"]
    edges = np.vstack((grouped["flow"], grouped["exchange"]))
    n_flow = len(grouped["flow"])
    counts = np.bincount(labels.ravel(), minlength=len(types) + 1)
    if len(grouped["omitted_mm"]) or not np.array_equal(counts[1:], data["n_voxels"]):
        raise ValueError("Selected geometry failed the ROI node/voxel ownership check")
    begin = perf_counter()
    axis = ("IL", "XL", "k").index(config["axis"])
    (grid, matrix), owners = fine_grid(labels, types, axis, config["exchange_ratio"])
    grid_seconds = perf_counter() - begin
    emit(
        "roi_assembled",
        "Assembled the fine-grid operator on occupied voxels.",
        metrics={"roi": roi, "voxels": len(owners), "nodes": len(types), "edges": len(edges)},
    )
    begin = perf_counter()
    rows, fields, packed = trace_solve(grid, matrix, owners, edges, config["mode"])
    schur_seconds = perf_counter() - begin
    pressures = np.stack([p for p, _ in packed])
    fluxes = np.stack([q for _, q in packed])
    times = np.array([r["time_star"] for r in rows])
    ids = np.arange(1, len(types) + 1, dtype="i4")
    if not (np.isfinite(pressures).all() and np.isfinite(fluxes).all()):
        raise ArithmeticError("Nonfinite recovered pressure or flux")
    metrics = dict(
        roi=roi,
        block=block,
        axis=config["axis"],
        mode=config["mode"],
        exchange_ratio=config["exchange_ratio"],
        nodes=len(ids),
        edges=len(edges),
        flow=n_flow,
        exchange=len(edges) - n_flow,
        steps=len(rows),
        times_star=times.tolist(),
        fine_voxels=len(owners),
        active_voxels=rows[-1]["n_active"],
        interface_dof=rows[-1]["n_interface"],
        eliminated_internal_dof=rows[-1]["internal_eliminated"],
        grid_seconds=grid_seconds,
        schur_seconds=schur_seconds,
        q_out_star=float(rows[-1]["q_out_star"]),
        max_node_residual=float(max(r["max_node_residual"] for r in rows)),
        max_balance_abs=float(max(r["balance_abs"] for r in rows)),
        units="dimensionless",
        id_namespace=namespace,
        physical_status="index_only",
    )
    if compare:
        emit(
            "schur_solved",
            "Recovered the fine-cell solution and original-face fluxes. Starting the fine reference solve.",
        )
        begin = perf_counter()
        reference, exact = solve(grid, matrix, config["mode"])
        metrics["reference_seconds"] = perf_counter() - begin
        trials = []
        for row, ref, field, reference_field in zip(rows, reference, fields, exact, strict=True):
            error = float(abs(row["q_out_star"] - ref["q_out_star"]))
            difference = float(np.max(abs(field - reference_field), initial=0.0))
            if difference >= 1.0e-6 or error >= 3.0e-7 * max(1.0, abs(ref["q_out_star"])):
                raise ArithmeticError("Independent same-grid comparison exceeds source tolerances")
            trials.append(
                {
                    "time_star": row["time_star"],
                    "schur_q_out_star": row["q_out_star"],
                    "reference_q_out_star": ref["q_out_star"],
                    "absolute_q_error": error,
                    "relative_q_error_pct": (
                        100.0 * error / abs(ref["q_out_star"])
                        if abs(ref["q_out_star"]) > 1e-12
                        else None
                    ),
                    "max_field_difference": difference,
                    "reference_max_cell_residual": ref["max_cell_residual"],
                }
            )
        metrics.update(
            max_field_difference=max(r["max_field_difference"] for r in trials),
            max_absolute_q_error=max(r["absolute_q_error"] for r in trials),
        )
        out.json(
            "schur_comparison",
            "schur_comparison.json",
            {
                "metrics": metrics,
                "time_steps": trials,
                "method": "Schur interface CG with recovered interiors vs fine-voxel CG",
                "timing": "single local wall-clock measurement per complete solve, assembly timed separately",
                "scope": "prescribed single-phase index-domain trial",
            },
            "dimensionless",
        )
    edge_id = np.r_[np.arange(1, n_flow + 1), np.arange(1, len(edges) - n_flow + 1)]
    out.npz(
        "roi_state",
        "roi_state.npz",
        {
            "node_pressure_star": pressures,
            "edge_flux_star": fluxes,
            "times": times,
            "edge_endpoints": edges[:, :2],
            "n_flow": np.int64(n_flow),
            "node_id": ids,
            "edge_id_in_kind": edge_id,
            "id_namespace": np.array(namespace),
        },
        STAR,
    )
    out.npz(
        "roi_geometry",
        "roi_geometry.npz",
        {
            "node_id": ids,
            "node_type": types,
            "center_il_xl_k": data["center_il_xl_k"],
            "n_voxels": counts[1:],
            "reference_offsets_half_open": np.array(settings["bounds"]),
            "edge_endpoints": edges[:, :2],
            "face_counts": edges[:, 2:],
            "n_flow": np.int64(n_flow),
            "id_namespace": np.array(namespace),
        },
        "native IL/XL/k index",
    )
    out.csv("balance", "balance.csv", rows, "dimensionless")
    return metrics
