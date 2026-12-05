"""Model-scoped graph queries. Public IDs retain original 1-based archive order."""

import numpy as np
from .common import KEYS, NAMES, checked, integer


def node_row(model, raw):
    return integer(raw, "node ID", 1, model["counts"]["nodes"]) - 1


def edge_row(model, key):
    parts = str(key).split(":")
    checked(
        len(parts) == 2 and parts[0] in ("flow", "exchange"), "Edge ID must be flow:N or exchange:N"
    )
    kind = parts[0]
    n = model["counts"][kind]
    return (
        integer(parts[1], kind + " ID", 1, n)
        - 1
        + (model["counts"]["flow"] if kind == "exchange" else 0)
    )


def edge_key(model, i):
    nf = model["counts"]["flow"]
    return f"flow:{i+1}" if i < nf else f"exchange:{i-nf+1}"


def summary_node(db, m, i):
    key = m["id"]
    xyz = db.array(key, "xyz")[i].tolist()
    ptr = db.array(key, "indptr")
    return {
        "id": i + 1,
        "model": key,
        "kind": NAMES[int(db.array(key, "type")[i])],
        "xyz": xyz,
        "il": xyz[1],
        "xl": xyz[0],
        "k": xyz[2],
        "voxel_count": int(db.array(key, "voxels")[i]),
        "component": int(db.array(key, "component")[i]),
        "degree": int(ptr[i + 1] - ptr[i]),
    }


def node(db, m, key):
    i = node_row(m, key)
    result = summary_node(db, m, i)
    name = m["id"]
    count = result["voxel_count"]
    result.update(
        source=m["source"],
        node_source=m["node_source"],
        domain="native_index",
        physical_status="index_only",
        pv=None,
    )
    if m["node_source"]:
        total = db.array(name, "attr_sum")[:, i]
        valid = db.array(name, "attr_count")[:, i]
        result.update(
            p_raw=float(db.array(name, "p_raw")[i]),
            roi_boundary=bool(db.array(name, "roi_boundary")[i]),
            min_il_xl_k=db.array(name, "min_il_xl_k")[i].tolist(),
            max_il_xl_k=db.array(name, "max_il_xl_k")[i].tolist(),
            attributes={
                a: {
                    "raw_sum": float(s),
                    "valid_count": int(c),
                    "mean": float(s / c) if c else None,
                    "coverage": int(c) / count,
                }
                for a, s, c in zip(KEYS, total, valid)
            },
        )
    else:
        result.update(
            attributes=None, min_il_xl_k=None, max_il_xl_k=None, p_raw=None, roi_boundary=None
        )
    return result


def summary_edge(db, m, i):
    a, b, *faces = db.array(m["id"], "edges")[i].tolist()
    eid = edge_key(m, i)
    return {
        "id": eid,
        "model": m["id"],
        "kind": eid.split(":")[0],
        "src": a,
        "dst": b,
        "faces": faces,
        "face_total": sum(faces),
    }


def side_stats(raw_sum, valid, suspect, face_count):
    def one(j, side):
        c = int(valid[j, side])
        s = float(raw_sum[j, side])
        bad = int(suspect[j, side])
        return {
            "raw_sum": s,
            "valid_count": c,
            "suspect_count": bad,
            "mean": s / c if c else None,
            "coverage": c / face_count,
        }

    return {k: {"src": one(j, 0), "dst": one(j, 1)} for j, k in enumerate(KEYS)}


def edge(db, m, key):
    i = edge_row(m, key)
    result = summary_edge(db, m, i)
    result.update(
        source=m["edges_source"],
        domain="native_index",
        physical_status="index_only",
        transmissibility=None,
    )
    if m["id"] == "full__block16":
        raw = db.array("interfaces", "raw_sum")[:, i]
        valid = db.array("interfaces", "valid_count")[:, i]
        suspect = db.array("interfaces", "suspect_count")[:, i]
        result.update(
            attributes=side_stats(raw, valid, suspect, result["face_total"]),
            attributes_source="increment/results/全区接触面属性.npz",
            g_facecount_unit=int(db.array("interfaces", "g_facecount_unit")[i]),
            g_halfdistance_unit=float(db.array("interfaces", "g_halfdistance_unit")[i]),
        )
    else:
        from .voxels import face_attributes

        result.update(face_attributes(db, m, result))
    return result


def incidence(db, m, raw):
    i = node_row(m, raw)
    ptr = db.array(m["id"], "indptr")
    return db.array(m["id"], "incidence")[ptr[i] : ptr[i + 1]]


def search(db, m, q, what):
    key = m["id"]
    total = m["counts"][what]
    ids = None
    kind = q.get("kind")
    edges = what == "edges"

    def restrict(indices):
        nonlocal ids
        ids = indices if ids is None else np.intersect1d(ids, indices, assume_unique=True)

    if q.get("id") not in ("", None):
        restrict(np.array([edge_row(m, q["id"]) if edges else node_row(m, q["id"])]))
    if edges:
        for k in ("node", "src", "dst"):
            if q.get(k) not in ("", None):
                idx = incidence(db, m, q[k])
                if k != "node":
                    col = 0 if k == "src" else 1
                    idx = idx[db.array(key, "edges")[idx, col] == int(q[k])]
                restrict(idx)
        if kind:
            checked(kind in ("flow", "exchange", "completion"), "Unknown edge kind")
            nf = m["counts"]["flow"]
            start, end = {"flow": (0, nf), "exchange": (nf, total), "completion": (0, 0)}[kind]
            if ids is None:
                ids = range(start, end)
            else:
                ids = ids[(ids >= start) & (ids < end)]
    else:
        if kind:
            kind = {"M": "M_v", "M_vug": "M_v", "M_m": "M_matrix"}.get(kind, kind)
            checked(kind in (*NAMES[1:], "W"), "Unknown node kind")
            restrict(
                np.array([], dtype="i4")
                if kind == "W"
                else db.array(key, "type" + str(NAMES.index(kind)))
            )
        if q.get("component") not in ("", None):
            component = integer(q["component"], "component", 0, 2**31 - 1)
            if ids is None:
                restrict(np.flatnonzero(db.array(key, "component") == component))
            else:
                ids = ids[db.array(key, "component")[ids] == component]
    if ids is None:
        ids = range(total)
    offset = integer(q.get("offset", 0), "offset", 0, 2**31 - 1)
    limit = integer(q.get("limit", 50), "limit", 1, 500)
    describe = summary_edge if edges else summary_node
    return {
        "model": key,
        "total": len(ids),
        "offset": offset,
        "limit": limit,
        "items": [describe(db, m, int(i)) for i in ids[offset : offset + limit]],
    }
