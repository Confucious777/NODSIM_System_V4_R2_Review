"""Provenance-tagged simulation output and recorded experimental measurements."""

from copy import deepcopy
import json
from .common import ROIS, STORE, checked, integer
from .graph import edge_row, node_row
from .store import read_json

TABLE_NAMES = (
    "comparison",
    "errors",
    "schur",
    "conservation",
    "face_checks",
    "object_traces",
    "candidates",
    "raw_samples",
    "figures",
)


def dynamic_info(db, q):
    roi = q.get("roi", "fault_track")
    model = q.get("model")
    if model is not None:
        m = db.model(model)
        checked(
            m["block"] == 16 and ("roi" not in q or roi == m["roi"]),
            "Dynamic arrays require the matching block16 ROI",
        )
        roi = m["roi"]
    case = q.get("case", "transient")
    checked(roi in ROIS and case in ("steady", "transient"), "Unknown ROI dynamic run")
    return next(d for d in db.meta["dynamic"] if d["roi"] == roi and d["case"] == case)


def dynamic(db, q):
    d = dynamic_info(db, q)
    m = db.model(d["model"])
    step = integer(q.get("step", 0), "step", 0, len(d["times"]) - 1)
    table = d["roi"] + "_" + d["case"]
    p = db.array(table, "p")
    flux = db.array(table, "q")
    edges = db.array(m["id"], "edges")
    out = dict(
        deepcopy(d),
        domain="native_index",
        data_kind="real_roi_single_phase",
        unit="dimensionless",
        axis="k",
        exchange_trial_ratio=0.1,
        step=step,
        time_star=d["times"][step],
        n_flow=m["counts"]["flow"],
    )
    checked(not ("node" in q and "edge" in q), "Choose one dynamic object per query")
    if "node" in q:
        idx = node_row(m, q["node"])
        out.update(node=idx + 1, node_pressure_star=p[:, idx].tolist())
    elif "edge" in q:
        idx = edge_row(m, q["edge"])
        out.update(
            edge=q["edge"],
            edge_endpoints=edges[idx, :2].tolist(),
            edge_flux_star=flux[:, idx].tolist(),
        )
    else:
        out.update(
            node_pressure_star=p[step].tolist(),
            edge_flux_star=flux[step].tolist(),
            edge_endpoints=edges[:, :2].tolist(),
        )
    return out


def read_table(db, q, synthetic):
    name = q.get("name", "history" if synthetic else "schur")
    if not synthetic and name == "runtime":
        path = STORE / "measurements.json"
        checked(path.is_file(), "Run python -m datahub.measure to record local performance")
        report = json.loads(path.read_bytes())
        checked(
            report["generation"] == db.meta["fingerprint"],
            "Measurements belong to another index generation",
        )
        return report
    checked(
        name in (("history", "well") if synthetic else TABLE_NAMES),
        "Unknown series or measurement table",
    )
    doc = read_json(db.path / "tables" / (name + ".json"))
    rows = doc["rows"]
    cols = doc["columns"]
    # Match the original columns, including both categorical values and numeric trial parameters.
    for key in (
        "roi",
        "block",
        "axis",
        "mode",
        "model",
        "well",
        "use",
        "exchange_trial_ratio",
        "time_star",
        "active_mode",
    ):
        if key in q:
            checked(key in cols, "Unknown table filter " + key)
            rows = [r for r in rows if str(r.get(key)) == str(q[key])]
    offset = integer(q.get("offset", 0), "offset", 0, 2**31 - 1)
    limit = integer(q.get("limit", 500), "limit", 1, 2000)
    result = {
        "name": name,
        "data_kind": "synthetic" if synthetic else "source_measurements",
        "columns": list(cols),
        "rows": deepcopy(rows[offset : offset + limit]),
        "offset": offset,
        "limit": limit,
        "total": len(rows),
        "source": doc["source"],
    }
    if name == "history":
        result["summary"] = deepcopy(db.meta["history_summary"])
    return result
