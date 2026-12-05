"""Exact label ownership, positive-axis interfaces and unsmoothed voxel boundary geometry."""

import numpy as np

from . import graph, seismic
from .common import COLORS, KEYS, NAMES, checked, integer, prefix, sample_indices
from .scenes import allocate, layer
from .store import mapped, read_json

FACE_AXES = ("IL", "XL", "k")
# A face is specified by its lower-index voxel and axis, irrespective of label ordering.
EYE = np.eye(3, dtype=np.int32)
MAX_OBJECT_BOX = 1_000_000


def label_source(m, key="labels"):
    return (
        ("native/" + m["id"] + "/" if m["roi"] == "full" else "legacy/" + prefix(m["id"]))
        + key
        + ".npy"
    )


def grid(db, m, key):
    checked(key in m["labels"], f"Original {key} grid unavailable for " + m["id"])
    if m["roi"] == "full":
        return mapped(db.disk(label_source(m, key)))
    return db.array(m["id"], key)


def grid_position(m, q):
    return np.array(
        [
            integer(q.get(name), name, o, o + n - 1)
            for name, o, n in zip(("il", "xl", "k"), m["origin"], m["shape"])
        ]
    )


def raw_point(db, m, location):
    result = {}
    for key in KEYS:
        sampled, sid = seismic.at_reference(db, key, location, m)
        value = float(sampled[0])
        finite = np.isfinite(value)
        result[key] = {
            "value": value if finite else None,
            "qc": (
                "unavailable"
                if not finite
                else "suspect_negative" if key == "M" and value < 0 else "valid"
            ),
            "source": sid,
            "native_k": int(location[2]) + (4 if key == "D" else 0),
        }
    return result


def voxel(db, m, q):
    location = grid_position(m, q)
    pos = tuple(location - m["origin"])
    label = int(grid(db, m, "labels")[pos])
    c = int(grid(db, m, "classes")[pos])
    raw = raw_point(db, m, location)
    cfg = m["config"]["config"]
    v = {k: d["value"] for k, d in raw.items()}

    def ge(key, threshold):
        cutoff = float(np.array(threshold, dtype=db.attrs[key]["cache_dtype"]))
        return v[key] >= cutoff if v[key] is not None else None

    threshold = float(np.float32(1e-5))
    d_high = ge("D", cfg["d_high"])
    f_joint = ge("F", cfg["f_joint"])
    masks = {
        "D_available": v["D"] is not None,
        "D_high": d_high,
        "F_high": ge("F", cfg["f_high"]),
        "F_joint_low": f_joint,
        "DF_joint": False if d_high is False or f_joint is False else d_high and f_joint,
        "C_high": v["C"] > threshold if v["C"] is not None else None,
        "V_high": v["V"] > threshold if v["V"] is not None else None,
        "M_suspect": v["M"] < 0 if v["M"] is not None else None,
        "P_available": v["P"] is not None,
    }
    return {
        "model": m["id"],
        "domain": "native_index",
        "il": int(location[0]),
        "xl": int(location[1]),
        "k": int(location[2]),
        "label": label,
        "owner": label or None,
        "class_code": c,
        "kind": NAMES[c],
        "source": label_source(m),
        "class_source": label_source(m, "classes"),
        "raw": raw,
        "masks": masks,
        "node": graph.summary_node(db, m, label - 1) if label else None,
    }


def extent(db, m, idx):
    checked(m["node_source"] is not None, "Object bounding index unavailable for " + m["id"])
    lo = db.array(m["id"], "min_il_xl_k")[idx].astype("i4")
    hi = db.array(m["id"], "max_il_xl_k")[idx].astype("i4")
    return lo, hi


def crop(db, m, lo, hi):
    origin = np.asarray(m["origin"])
    hi = np.minimum(hi, origin + m["shape"] - 1)
    lo = np.maximum(lo, origin)
    checked(
        (hi >= lo).all() and int(np.prod(hi - lo + 1)) <= MAX_OBJECT_BOX,
        "Invalid or oversized object bounds",
    )
    region = tuple(slice(int(a), int(b) + 1) for a, b in zip(lo - origin, hi - origin))
    return np.asarray(grid(db, m, "labels")[region]), lo


def object_surface(db, m, node, other=None):
    # The halo keeps a neighboring endpoint distinguishable even at the object's own bounding box.
    lo, hi = extent(db, m, node - 1)
    labels, origin = crop(db, m, lo - 1, hi + 1)
    mask = labels == node
    actual = int(mask.sum())
    checked(
        actual == int(db.array(m["id"], "voxels")[node - 1]), "Node bounds/owner counts disagree"
    )
    padded = np.pad(labels, 1)
    all_pos = []
    all_axis = []
    all_sign = []
    for axis in range(3):
        for sign in (-1, 1):
            sl = [slice(1, -1)] * 3
            sl[axis] = slice(None, -2) if sign < 0 else slice(2, None)
            neighbor = padded[tuple(sl)]
            visible = mask & (neighbor != node)
            if other is not None:
                visible &= neighbor != other
            coords = np.argwhere(visible) + origin
            if len(coords):
                all_pos.append(coords)
                all_axis.extend([axis] * len(coords))
                all_sign.extend([sign] * len(coords))
    if not all_pos:
        return np.empty((0, 3), "i4"), np.empty(0, "i4"), np.empty(0, "i4")
    return np.concatenate(all_pos), np.array(all_axis), np.array(all_sign)


def physical_faces(db, m, e):
    group = "roi-evidence/" + m["id"]
    if (db.path / group / "face_ptr.npy").is_file():
        i = graph.edge_row(m, e["id"])
        ptr = db.array(group, "face_ptr")
        words = db.array(group, "face_words")[ptr[i] : ptr[i + 1]]
        lower = np.column_stack(np.unravel_index(words // 6, tuple(m["shape"]))) + m["origin"]
        return lower, (words % 6) // 2, (words % 2).astype(bool)
    a, b = e["src"], e["dst"]
    la, ha = extent(db, m, a - 1)
    lb, hb = extent(db, m, b - 1)
    # Every shared face has both voxels within this one-voxel enlargement of the boxes' intersection.
    L, origin = crop(db, m, np.maximum(la, lb) - 1, np.minimum(ha, hb) + 1)
    lows = []
    axes = []
    flipped = []
    for axis in range(3):
        lo = [slice(None)] * 3
        hi = lo.copy()
        lo[axis] = slice(None, -1)
        hi[axis] = slice(1, None)
        left = L[tuple(lo)]
        right = L[tuple(hi)]
        u = np.argwhere(((left == a) & (right == b)) | ((left == b) & (right == a)))
        checked(len(u) == e["faces"][axis], "Source and reconstructed shared-face counts disagree")
        if len(u):
            lows.append(u + origin)
            axes.extend([axis] * len(u))
            flipped.append(left[tuple(u.T)] == b)
    return np.concatenate(lows), np.asarray(axes, dtype="i4"), np.concatenate(flipped)


def face_sides(geometry):
    lower, axes, flipped = geometry
    upper = lower + EYE[axes]
    return np.where(flipped[:, None], upper, lower), np.where(flipped[:, None], lower, upper)


def face_attributes(db, m, e, geometry=None):
    group = "roi-evidence/" + m["id"]
    if (db.path / group / "raw_sum.npy").is_file():
        i = graph.edge_row(m, e["id"])
        sources = read_json(db.path / "roi-evidence" / "sources.json")[m["roi"]]
        if len(sources) == len(KEYS):
            attrs = graph.side_stats(
                db.array(group, "raw_sum")[:, i],
                db.array(group, "valid_count")[:, i],
                db.array(group, "suspect_count")[:, i],
                e["face_total"],
            )
            return {
                "attributes": attrs,
                "attributes_source": dict(sources),
                "g_facecount_unit": e["face_total"],
                "g_halfdistance_unit": float(db.array(group, "g")[i]),
            }
    if (
        not m["node_source"]
        or "labels" not in m["labels"]
        or (m["roi"] == "full" and not db.present(label_source(m)))
    ):
        return {
            "attributes": None,
            "attributes_source": None,
            "g_facecount_unit": e["face_total"],
            "g_halfdistance_unit": None,
        }
    geometry = physical_faces(db, m, e) if geometry is None else geometry
    lower, axis, _ = geometry
    src, dst = face_sides(geometry)
    ordered = np.vstack([src, dst])
    totals = np.zeros((8, 2))
    valid = np.zeros((8, 2), "i4")
    suspect = valid.copy()
    sources = {}
    for j, key in enumerate(KEYS):
        v, origin = seismic.at_reference(db, key, ordered, m)
        sources[key] = origin
        v = v.reshape(2, -1)
        bad = (v < 0) if key == "M" else np.zeros_like(v, dtype=bool)
        ok = np.isfinite(v) & ~bad
        totals[j] = np.where(ok, v, 0).sum(axis=1)
        valid[j] = ok.sum(axis=1)
        suspect[j] = bad.sum(axis=1)
    attrs = graph.side_stats(totals, valid, suspect, e["face_total"])
    for key, sid in sources.items():
        if sid is None:
            attrs[key] = {side: {k: None for k in attrs[key][side]} for side in ("src", "dst")}
    centers = db.array(m["id"], "xyz")[[e["src"] - 1, e["dst"] - 1]][:, [1, 0, 2]]
    plane = lower[np.arange(len(axis)), axis] + 0.5
    dist = np.maximum(0.5, np.abs(centers[:, axis] - plane))
    return {
        "attributes": attrs,
        "attributes_source": sources,
        "g_facecount_unit": e["face_total"],
        "g_halfdistance_unit": float(np.sum(1 / dist.sum(axis=0))),
    }


def face_id(edge, axis, lower):
    return f"{edge}|{FACE_AXES[axis]}|" + ",".join(map(str, lower))


def contact(db, m, q):
    idx = graph.edge_row(m, q.get("id"))
    e = graph.summary_edge(db, m, idx)
    geometry = physical_faces(db, m, e)
    lower, axis, flip = geometry
    src, dst = face_sides(geometry)
    offset = integer(q.get("offset", 0), "offset", 0, 2**31 - 1)
    limit = integer(q.get("limit", 80), "limit", 1, 2048)
    items = [
        {
            "id": face_id(e["id"], axis[i], lower[i]),
            "axis": FACE_AXES[axis[i]],
            "lower": lower[i].tolist(),
            "src_voxel": src[i].tolist(),
            "dst_voxel": dst[i].tolist(),
        }
        for i in range(offset, min(len(axis), offset + limit))
    ]
    stats = (
        graph.edge(db, m, e["id"])
        if m["id"] == "full__block16"
        else face_attributes(db, m, e, geometry)
    )
    return {
        **e,
        **stats,
        "domain": "native_index",
        "source": label_source(m),
        "face_counts": e["faces"],
        "total": len(axis),
        "items": items,
        "offset": offset,
        "limit": limit,
    }


def face_detail(db, m, q):
    parts = str(q.get("id", "")).split("|")
    checked(len(parts) == 3 and parts[1] in FACE_AXES, "Invalid face pick ID")
    eid, axis, triplet = parts
    coords = triplet.split(",")
    checked(len(coords) == 3, "Face ID requires IL,XL,k")
    lo = grid_position(m, dict(zip(("il", "xl", "k"), coords)))
    hi = lo + EYE[FACE_AXES.index(axis)]
    grid_position(m, dict(zip(("il", "xl", "k"), hi)))
    e = graph.summary_edge(db, m, graph.edge_row(m, eid))
    lab = grid(db, m, "labels")
    left = int(lab[tuple(lo - m["origin"])])
    right = int(lab[tuple(hi - m["origin"])])
    checked({left, right} == {e["src"], e["dst"]}, "Face does not belong to this edge")
    src, dst = (lo, hi) if left == e["src"] else (hi, lo)
    return {
        **e,
        "edge": eid,
        "id": q["id"],
        "axis": axis,
        "lower": lo.tolist(),
        "src_voxel": src.tolist(),
        "dst_voxel": dst.tolist(),
        "src_attributes": raw_point(db, m, src),
        "dst_attributes": raw_point(db, m, dst),
        "source": label_source(m),
    }


def face_vertices(centers, axes, signs):
    # Input operations are in [IL,XL,k]; convert to viewer [XL,IL,k] only after construction.
    corners = np.array(
        [[-0.5, -0.5], [-0.5, 0.5], [0.5, 0.5], [-0.5, -0.5], [0.5, 0.5], [0.5, -0.5]]
    )
    vertices = np.repeat(centers[:, None, :], 6, axis=1)
    for axis in range(3):
        mask = axes == axis
        for j, tangent in enumerate(k for k in range(3) if k != axis):
            vertices[mask, :, tangent] += corners[:, j]
    vertices = vertices[:, :, [1, 0, 2]]
    reverse = np.asarray(signs) != np.choose(axes, [1, -1, 1])
    vertices[reverse] = vertices[reverse][:, [0, 2, 1, 3, 5, 4]]
    return vertices


def surface_layer(db, m, node, geom, limit, name, opacity):
    centers, axes, signs = geom
    ids = sample_indices(len(centers), limit)
    if not len(ids):
        return None
    positions = centers[ids]
    ax = axes[ids]
    fc = positions + EYE[ax] * signs[ids, None] * 0.5
    vox_ids = [",".join(map(str, p)) for p in positions]
    kind = NAMES[db.array(m["id"], "type")[node - 1]]
    return layer(
        name,
        "triangles",
        "voxel",
        m["id"],
        face_vertices(fc, ax, signs[ids]),
        [v for v in vox_ids for _ in range(2)],
        color=COLORS[kind],
        opacity=opacity,
        node=node,
        node_kind=kind,
        pick="voxel",
    )


def evidence_scene(db, q, view, limit):
    default_model = "fault_track__block16"
    examples = db.meta["examples"]
    kind = q.get("kind")
    if view == "units" and kind in ("C", "M", "M_v", "F"):
        label = {"M_v": "M"}.get(kind, kind)
        ref = next((x for x in examples["traces"] if x["object_type"] == label), None)
        if ref:
            default_model = ref["ROI"]
    model = q.get("model", q.get("roi", default_model.split("__")[0]) + "__block16")
    m = db.model(model)
    info = {
        "source": label_source(m),
        "roi": m["roi"],
        "data_kind": "field_label",
        "zMode": "native-k",
    }
    if view == "units":
        kind = {"M": "M_v"}.get(kind, kind) if kind else "F"
        checked(kind in (*NAMES[1:], "W"), "Unknown unit kind")
        nodes = db.array(model, "type")
        if "node" in q or "id" in q:
            node = graph.node_row(m, q.get("node", q.get("id"))) + 1
            checked(
                "kind" not in q or NAMES[int(nodes[node - 1])] == kind,
                "Selected node is a different kind",
            )
        else:
            idx = np.flatnonzero(nodes == NAMES.index(kind)) if kind in NAMES else np.empty(0, "i4")
            if not len(idx):
                return (
                    m,
                    [],
                    dict(
                        info,
                        status="blocked_data",
                        reason="No observed " + kind + " object in this model",
                    ),
                )
            ref = next(
                (
                    x
                    for x in examples["traces"]
                    if x["ROI"] == model and x["object_type"] == {"M_v": "M"}.get(kind, kind)
                ),
                None,
            )
            node = (
                int(ref["node_id"])
                if ref
                else int(idx[np.argmax(db.array(model, "voxels")[idx])]) + 1
            )
        geom = object_surface(db, m, node)
        part = surface_layer(
            db, m, node, geom, limit // 2, "体素 · " + NAMES[int(nodes[node - 1])], 1.0
        )
        return (
            m,
            [part],
            dict(
                info,
                node=node,
                voxel_count=int(db.array(model, "voxels")[node - 1]),
                surface_faces=len(geom[0]),
            ),
        )
    checked(kind is None or kind in ("flow", "exchange"), "Unknown contact kind")
    key = q.get("edge", q.get("id"))
    kind = kind or ("flow" if m["counts"]["flow"] else "exchange")
    if key is None:
        ref = examples["contacts"][kind]
        key = ref["edge"] if model == ref["model"] else kind + ":1"
    row = graph.edge_row(m, key)
    e = graph.summary_edge(db, m, row)
    checked("kind" not in q or e["kind"] == kind, "Contact kind differs from edge ID")
    geom = physical_faces(db, m, e)
    lower, axes, flipped = geom
    side_a = object_surface(db, m, e["src"], other=e["dst"])
    side_b = object_surface(db, m, e["dst"], other=e["src"])
    face_budget, a_budget, b_budget = allocate(
        [len(lower), len(side_a[0]), len(side_b[0])], limit // 2
    )
    budgets = (a_budget, b_budget, face_budget)
    layers = [
        surface_layer(db, m, e["src"], side_a, budgets[0], "端点 A", 0.42),
        surface_layer(db, m, e["dst"], side_b, budgets[1], "端点 B", 0.42),
    ]
    ix = sample_indices(len(lower), budgets[2])
    a = axes[ix]
    center = lower[ix] + EYE[a] * 0.5
    ids = [face_id(key, int(ax), lo) for ax, lo in zip(a, lower[ix])]
    layers.append(
        layer(
            "共享接触面",
            "triangles",
            "contact_face",
            model,
            face_vertices(center, a, np.where(flipped[ix], -1, 1)),
            [v for v in ids for _ in range(2)],
            color=COLORS["face"],
            edge=key,
            pick="face",
        )
    )
    return (
        m,
        [l for l in layers if l is not None],
        dict(
            info,
            edge=key,
            src=e["src"],
            dst=e["dst"],
            face_counts=e["faces"],
            face_total=len(lower),
        ),
    )


def ownership(db, m, q):
    idx = graph.node_row(m, q.get("id"))
    node = idx + 1
    lo, hi = extent(db, m, idx)
    L, origin = crop(db, m, lo, hi)
    voxels = np.argwhere(L == node) + origin
    total = len(voxels)
    checked(total == int(db.array(m["id"], "voxels")[idx]), "Owner count differs from source")
    offset = integer(q.get("offset", 0), "offset", 0, 2**31 - 1)
    limit = integer(q.get("limit", 100), "limit", 1, 2048)
    out = {
        "id": node,
        "model": m["id"],
        "source": label_source(m),
        "domain": "native_index",
        "coordinate_order": ["IL", "XL", "k"],
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": voxels[offset : offset + limit].tolist(),
    }
    if "other" in q:
        other = db.model(q["other"])
        checked(m["bounds"] == other["bounds"], "Comparisons require the same ROI")
        labels = grid(db, other, "labels")[tuple((voxels - other["origin"]).T)]
        keys, counts = np.unique(labels, return_counts=True)
        if q.get("include_other_labels") == "1":
            out["other_labels"] = labels[offset : offset + limit].tolist()
        out["overlap"] = {
            "model": other["id"],
            "source": label_source(other),
            "items": [{"label": int(k), "voxels": int(c)} for k, c in zip(keys, counts)],
        }
    return out
