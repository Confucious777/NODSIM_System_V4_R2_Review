"""Read only the artifacts registered by the selected completed job. No cross-version joins."""

import csv
import json
from pathlib import Path
import numpy as np
from .store import Fault

TYPE_NAMES = {1: "C", 2: "F", 3: "M_v", 4: "M_matrix"}
COLORS = {
    "C": "#00A087",
    "F": "#D9854F",
    "M": "#4C9BC4",
    "M_v": "#4C9BC4",
    "M_matrix": "#9D907C",
    "flow": "#C18B5B",
    "exchange": "#5C9BB8",
}


def typed_csv(path, *, text_fields=()):
    def scalar(raw):
        if raw is None or raw == "":
            return None
        try:
            n = float(raw)
            return n if np.isfinite(n) else None
        except ValueError:
            return raw

    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [
            {k: v if k in text_fields else scalar(v) for k, v in row.items()} for row in csv.DictReader(stream)
        ]


def shape_points(points, kind, ids, namespace, values=None, scale=None):
    layer = {
        "name": kind,
        "kind": "node",
        "namespace": namespace,
        "primitive": "points",
        "ids": ids.tolist(),
        "xyz": points.ravel().tolist(),
        "color": COLORS.get(kind, "#687D89"),
    }
    if values is not None:
        lo, hi = scale
        stops = (
            np.asarray(
                [
                    [40, 62, 101],
                    [73, 123, 165],
                    [78, 173, 167],
                    [189, 214, 160],
                    [235, 203, 117],
                ]
            )
            / 255
        )
        unit = np.clip((values - lo) / max(1e-12, hi - lo), 0, 1) * 4
        rgb = np.stack(
            [np.interp(unit, np.arange(5), stops[:, i]) for i in range(3)], axis=1
        )
        rgb[~np.isfinite(values)] = np.asarray([168, 181, 191]) / 255
        layer["colors"] = rgb.ravel().tolist()
    return layer


def result_view(app, jid, q):
    job = app.worker.get(jid)
    if job["status"] != "succeeded":
        raise Fault(409, "UNPUBLISHED", "该任务尚无已发布成果")
    files = {
        a["role"]: app.worker.artifact(a["id"])[1]
        for a in app.worker.artifacts(jid=jid)
    }
    if q.get("scientific"):
        if "project_id" in q and job["project_id"] != q["project_id"]:
            raise Fault(404, "REFERENCE", "当前项目没有此任务")
        if q["scientific"] == "scenario_series":
            from .scenario_view import scenario_series

            return scenario_series(job, files)
        from .scientific_view import job_view

        return job_view(app, job, files, q)
    m = json.loads(
        (app.s.base / "runs" / jid / "published/result_manifest.json").read_text(
            encoding="utf-8-sig"
        )
    )
    doc = {
        "job_id": jid,
        "operation": job["operation"],
        "engine_id": job["engine_id"],
        "model_id": job["model_id"],
        "data_kind": m["data_kind"],
        "source": {k: v.name for k, v in files.items()},
        "metrics": m["metrics"],
    }
    if "well_series" in files or "history_series" in files:
        name = "well_series" if "well_series" in files else "history_series"
        doc.update(kind="series", series_type=name, rows=typed_csv(files[name]))
        return doc
    if "topology_metrics" in files:
        doc.update(kind="topology")
        return doc
    if "roi_state" in files:
        with np.load(files["roi_geometry"], allow_pickle=False) as g, np.load(
            files["roi_state"], allow_pickle=False
        ) as st:
            if not np.array_equal(
                g["edge_endpoints"], st["edge_endpoints"]
            ) or not np.array_equal(g["node_id"], st["node_id"]):
                raise Fault(409, "STATE_IDS", "计算状态与几何 ID 不匹配")
            times = st["times"]
            step = int(q.get("step", 0))
            if not 0 <= step < len(times):
                raise Fault(422, "STEP", "时间步越界")
            ids = g["node_id"]
            loc = g["center_il_xl_k"][:, [1, 0, 2]]
            types = np.array([TYPE_NAMES[int(k)] for k in g["node_type"]])
            edges = g["edge_endpoints"]
            nflow = int(g["n_flow"])
            pv = st["node_pressure_star"]
            qv = st["edge_flux_star"]
            values = pv[step]
            flux = qv[step]
            span = [float(np.min(pv)), float(np.max(pv))]
            qabs = float(np.max(np.abs(qv)))
            doc.update(
                times=times.tolist(), step=step, pressure_range=span, flux_abs_max=qabs
            )
    elif "nodes" in files and files["nodes"].suffix == ".npz":
        with np.load(files["nodes"], allow_pickle=False) as n, np.load(
            files["edges"], allow_pickle=False
        ) as e:
            ids = n["node_id"]
            loc = n["center_il_xl_k"][:, [1, 0, 2]]
            types = np.array([TYPE_NAMES[int(k)] for k in n["node_type"]])
            edges = np.vstack((e["flow"][:, :2], e["exchange"][:, :2]))
            nflow = len(e["flow"])
            values = flux = None
            span = None
    elif "nodes" in files and files["nodes"].suffix == ".csv":
        ns = typed_csv(files["nodes"])
        es = typed_csv(files["edges"])
        ids = np.array([x["node_id"] for x in ns], int)
        loc = np.array([[x[k] for k in ("xl_mean", "il_mean", "k_mean")] for x in ns])
        types = np.array([x["node_type"] for x in ns])
        es = sorted(es, key=lambda x: x["edge_type"] != "flow")
        edges = np.array([[x["src_id"], x["dst_id"]] for x in es], int)
        nflow = sum(x["edge_type"] == "flow" for x in es)
        values = flux = None
        span = None
    else:
        doc.update(kind="metrics")
        return doc
    row = {int(i): n for n, i in enumerate(ids)}
    layers = []
    details = {}
    for kind in sorted(set(types)):
        ix = np.flatnonzero(types == kind)
        layers.append(
            shape_points(
                loc[ix],
                kind,
                ids[ix],
                jid,
                values[ix] if values is not None else None,
                span,
            )
        )
    for i, ident in enumerate(ids):
        details[str(int(ident))] = {
            "节点 ID": int(ident),
            "类型": str(types[i]),
            "XL": float(loc[i, 0]),
            "IL": float(loc[i, 1]),
            "k": float(loc[i, 2]),
            "p*": None if values is None else float(values[i]),
        }
    for kind, idx in [("flow", range(nflow)), ("exchange", range(nflow, len(edges)))]:
        en = edges[list(idx)]
        labels = [f"{kind}:{i+1}" for i in range(len(en))]
        xyz = np.array([[loc[row[int(x)]] for x in e] for e in en])
        layer = {
            "name": kind,
            "kind": "edge",
            "namespace": jid,
            "primitive": "lines",
            "ids": labels,
            "xyz": xyz.ravel().tolist(),
            "color": COLORS[kind],
        }
        if flux is not None:
            f = flux[list(idx)]
            s = np.clip(f / max(qabs, 1e-15), -1, 1)
            rgb = (
                np.array(
                    [
                        np.interp(s, [-1, 0, 1], c)
                        for c in ([49, 224, 202], [109, 230, 102], [164, 233, 55])
                    ]
                ).T
                / 255
            )
            layer["colors"] = np.repeat(rgb, 2, axis=0).ravel().tolist()
        for n, i in enumerate(idx):
            details[labels[n]] = {
                "边键": labels[n],
                "src": int(edges[i, 0]),
                "dst": int(edges[i, 1]),
                "q*": None if flux is None else float(flux[i]),
            }
        layers.append(layer)
    doc.update(
        kind="geometry",
        scene={
            "domain": "native_index",
            "zMode": "native-k",
            "axes": ["XL", "IL", "k"],
            "roi": m["metrics"].get("roi", "roi24"),
            "source": jid,
            "counts": {"nodes": len(ids), "edges": len(edges)},
            "layers": layers,
        },
        details=details,
    )
    return doc
