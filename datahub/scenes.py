"""Bounded geometry batches with independent model IDs and the original [XL, IL, k] axes."""

import math

import numpy as np
from .common import AXES, COLORS, NAMES, PLANE_AXES, ROIS, checked, integer, sample_indices
from .dynamic import dynamic_info
from .graph import edge_key, edge_row, node_row
from .seismic import attribute, plane

SEQUENTIAL = ("#283E65", "#497BA5", "#4EADA7", "#BDD6A0", "#EBCB75")
DIVERGING = ("#497BA5", "#E5EBEC", "#D56A4D")


def rgb(hex_color):
    return np.array([int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)])


def shade(values, limits, palette=SEQUENTIAL, invalid=None):
    a, b = limits
    v = np.array(values, dtype="f8").ravel()
    swatches = np.array([rgb(c) for c in palette])
    x = np.linspace(0, 1, len(swatches))
    frac = np.clip((v - a) / (b - a), 0, 1) if b > a else np.full(v.shape, 0.5)
    out = np.stack([np.interp(frac, x, col) for col in swatches.T], axis=1)
    if invalid is not None:
        out[np.ravel(invalid)] = rgb(COLORS["unassigned"])
    return np.around(out, 5)


def allocate(sizes, limit):
    """Apportion a strict primitive budget. Small but nonempty classes receive representation."""
    sizes = np.array(sizes, dtype="i8")
    budgets = np.zeros(len(sizes), dtype="i8")
    while int(budgets.sum()) < min(limit, int(sizes.sum())):
        active = np.flatnonzero(budgets < sizes)
        remain = limit - int(budgets.sum())
        allot = max(1, remain // len(active))
        active = active[:remain]
        budgets[active] += np.minimum(allot, sizes[active] - budgets[active])
    return budgets.tolist()


def layer(name, primitive, kind, namespace, xyz, ids, color=None, colors=None, **extra):
    obj = {
        "name": name,
        "primitive": primitive,
        "kind": kind,
        "namespace": namespace,
        "xyz": np.asarray(xyz).ravel().tolist(),
        "ids": ids,
        **extra,
    }
    if colors is None:
        obj["color"] = color or COLORS[kind]
    else:
        obj["colors"] = colors.ravel().tolist()
    return obj


def graph_layers(db, m, limit, run=None, step=0, query=None):
    model = m["id"]
    xyz = db.array(model, "xyz")
    e = db.array(model, "edges")
    nf = m["counts"]["flow"]
    groups = [db.array(model, "type" + str(i)) for i in (1, 2, 3, 4)]
    q = query or {}
    kinds = [*NAMES[1:], "flow", "exchange"]
    kind = q.get("kind")
    checked(not kind or kind in (*kinds, "W", "completion"), "Unknown graph layer kind")
    pinned_nodes = []
    pinned_edge = None
    if "node" in q:
        pinned_nodes.append(node_row(m, q["node"]))
    if "edge" in q:
        pinned_edge = edge_row(m, q["edge"])
        pinned_nodes.extend((e[pinned_edge, :2] - 1).tolist())
    sizes = [len(g) for g in groups] + [nf, len(e) - nf]
    visible = [size if not kind or kind == name else 0 for name, size in zip(kinds, sizes)]
    budget = allocate(visible, limit)
    layers = []

    def include(sample, requested):
        if not len(sample) or not requested:
            return sample
        pinned = list(dict.fromkeys(requested))[: len(sample)]
        return np.r_[pinned, sample[~np.isin(sample, pinned)][: len(sample) - len(pinned)]].astype(
            "i4"
        )

    if run:
        runname = run["roi"] + "_" + run["case"]
        p = db.array(runname, "p")[step]
        flux = db.array(runname, "q")[step]
    for idx, group in enumerate(groups):
        rows = group[sample_indices(len(group), budget[idx])]
        kind = NAMES[idx + 1]
        rows = include(rows, [r for r in pinned_nodes if db.array(model, "type")[r] == idx + 1])
        if len(rows):
            color = shade(p[rows], run["p_range"]) if run else None
            layers.append(
                layer(kind, "points", kind, model, xyz[rows], (rows + 1).tolist(), colors=color)
            )
    for j, (kind, offset) in enumerate((("flow", 0), ("exchange", nf))):
        rows = sample_indices(sizes[4 + j], budget[4 + j]) + offset
        rows = include(
            rows,
            (
                [pinned_edge]
                if pinned_edge is not None and offset <= pinned_edge < offset + sizes[4 + j]
                else []
            ),
        )
        if len(rows):
            color = (
                np.repeat(shade(flux[rows], run["q_range"], DIVERGING), 2, axis=0) if run else None
            )
            layers.append(
                layer(
                    kind,
                    "lines",
                    kind,
                    model,
                    xyz[e[rows, :2] - 1],
                    [edge_key(m, i) for i in rows.tolist()],
                    colors=color,
                )
            )
    return layers


def seismic_layers(db, q, limit, display_range):
    a = attribute(db, q)
    axes = AXES if "axis" not in q and "index" not in q else (q.get("axis", "horizontal"),)
    budgets = allocate([limit] * len(axes), limit // 2)
    layers = []
    planes = []
    for axis, budget in zip(axes, budgets):
        checked(axis in AXES, "Unknown section axis")
        if budget < 1:
            continue
        d = AXES.index(axis)
        rd, cd = PLANE_AXES[d]
        height, width = a["shape"][rd], a["shape"][cd]
        rows = max(1, min(128, round((budget * height / width) ** 0.5)))
        cols = max(1, min(128, budget // rows))
        rows = min(rows, budget // cols)
        query = {**q, "axis": axis, "rows": rows, "cols": cols}
        native_axis = ("il", "xl", "k")[d]
        if native_axis in q and "index" not in q:
            query["index"] = q[native_axis]
        s = plane(db, query)
        r = np.array(s["rows"])
        c = np.array(s["cols"])
        nr = len(r)
        nc = len(c)

        def boundaries(v, dim, label):
            # Nearest sampled cell footprints are explicitly display LOD, picks retain the representative native voxel.
            start = int(q.get(label + "0", a["origin"][dim]))
            stop = int(q.get(label + "1", a["origin"][dim] + a["shape"][dim] - 1))
            return np.r_[start - 0.5, (v[:-1] + v[1:]) * 0.5, stop + 0.5]

        br = boundaries(r, rd, "row")
        bc = boundaries(c, cd, "col")
        rr, cc = np.indices((nr, nc))
        rr = rr.ravel()
        cc = cc.ravel()
        verts = np.empty((len(rr), 6, 3))
        verts[:, :, d] = s["index"]
        for t, (di, dj) in enumerate(((0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0))):
            verts[:, t, rd] = br[rr + di]
            verts[:, t, cd] = bc[cc + dj]
        centers = np.empty((len(rr), 3), dtype="i4")
        centers[:, d] = s["index"]
        centers[:, rd] = r[rr]
        centers[:, cd] = c[cc]
        ids = [f"{i},{j},{k}" for i, j, k in centers]
        ids = [v for v in ids for _ in range(2)]
        values = np.asarray(s["values"])
        color = shade(values, display_range, invalid=(values < 0) if a["id"] == "M" else None)
        layers.append(
            layer(
                axis,
                "triangles",
                "seismic",
                a["id"],
                verts[:, :, [1, 0, 2]],
                ids,
                colors=np.repeat(color, 6, axis=0),
                axis=axis,
                index=s["index"],
            )
        )
        planes.append(
            {
                "axis": axis,
                "index": s["index"],
                "source": s["source"],
                "samples": len(rr),
                "shape": s["shape"],
            }
        )
    return layers, planes


def scene(db, q):
    view = q.get("view", "network")
    limit = integer(q.get("limit", 3600), "limit", 1, 18000)
    checked(
        view in ("network", "fine", "coarse", "dynamic", "seismic", "units", "contacts"),
        "Unknown scene view",
    )
    extra = {}
    if view == "seismic":
        a = attribute(db, q)
        display_min = float(q.get("display_min", a["range"][0]))
        display_max = float(q.get("display_max", a["range"][1]))
        checked(math.isfinite(display_min) and math.isfinite(display_max - display_min)
                and display_min <= display_max and (display_min != display_max or
                    ("display_min" not in q and "display_max" not in q)), "Invalid display range")
        display_range = (display_min, display_max)
        layers, planes = seismic_layers(db, q, max(2, limit), display_range)
        model = a["id"]
        source = ", ".join(dict.fromkeys(p["source"] for p in planes))
        counts = {"samples": a["metadata"]["sample_total"]}
        extra = {
            "planes": planes,
            "display_range": list(display_range),
            "data_kind": "field_attribute",
            "roi": "full",
            "legend": {
                "label": a["id"],
                "unit": "原始属性值",
                "min": display_min,
                "max": display_max,
                "stops": list(SEQUENTIAL),
            },
        }
    elif view in ("units", "contacts"):
        from .voxels import evidence_scene

        m, layers, extra = evidence_scene(db, q, view, max(2, limit))
        model = m["id"]
        source = extra.pop("source")
        counts = dict(m["counts"])
    else:
        run = None
        step = 0
        if view == "dynamic":
            run = dynamic_info(db, q)
            model = run["model"]
            step = integer(q.get("step", 0), "step", 0, len(run["times"]) - 1)
            extra = {
                "case": run["case"],
                "step": step,
                "times": list(run["times"]),
                "time_star": run["times"][step],
                "p_range": list(run["p_range"]),
                "q_range": list(run["q_range"]),
                "unit": "dimensionless",
                "data_kind": "real_roi_single_phase",
            }
        else:
            roi = q.get("roi", "full" if view == "network" else "fault_track")
            checked(roi in ("full", *ROIS), "Unknown ROI")
            variant = "baseline" if view == "fine" else "block16"
            model = q.get("model", roi + "__" + variant)
            if view in ("fine", "coarse"):
                m = db.model(model)
                checked("roi" not in q or roi == m["roi"], "Conflicting model and ROI")
                model = m["roi"] + "__" + variant
        m = db.model(model)
        counts = dict(m["counts"])
        source = run["source"] if run else m["source"]
        layers = graph_layers(db, m, limit, run, step, q)
        extra["roi"] = m["roi"]
        if q.get("component_groups") == "1":
            checked(view in ("fine", "coarse") and m["roi"] != "full", "Component preview requires an archived ROI")
            components = db.array(model, "component")
            groups, totals = np.unique(components, return_counts=True)
            extra["component_groups"] = [
                {"id": int(key), "nodes": int(total)}
                for key, total in sorted(zip(groups, totals), key=lambda group: (-group[1], group[0]))
            ]
            for geometry in layers:
                if geometry["primitive"] == "points":
                    geometry["component_ids"] = components[np.asarray(geometry["ids"], dtype="i8") - 1].tolist()
        if run:
            extra["legend"] = {
                "label": "节点 p*",
                "unit": "无量纲",
                "min": run["p_range"][0],
                "max": run["p_range"][1],
                "stops": list(SEQUENTIAL),
            }
            extra["flux_legend"] = {
                "label": "边 q*",
                "unit": "无量纲",
                "min": run["q_range"][0],
                "max": run["q_range"][1],
                "stops": list(DIVERGING),
            }
        extra["bounds_il_xl_k"] = [[o, o + n - 1] for o, n in zip(m["origin"], m["shape"])]
        extra["block"] = m["block"]
    if limit == 1 and layers and layers[0]["primitive"] == "triangles":
        layers = layers[:1]
        item = layers[0]
        item["ids"] = item["ids"][:1]
        item["xyz"] = item["xyz"][:9]
        if "colors" in item:
            item["colors"] = item["colors"][:9]
    displayed = sum(len(x["ids"]) for x in layers)
    counts.update(
        displayed=displayed,
        limit=limit,
        displayed_points=sum(len(x["ids"]) for x in layers if x["primitive"] == "points"),
        displayed_lines=sum(len(x["ids"]) for x in layers if x["primitive"] == "lines"),
        displayed_triangles=sum(len(x["ids"]) for x in layers if x["primitive"] == "triangles"),
    )
    return {
        "view": view,
        "model": model,
        "domain": "native_index",
        "xyz_order": ["XL", "IL", "k"],
        "k_positive": "down",
        "zMode": "native-k",
        "axes": ["XL", "IL", "k"],
        "source": source,
        "counts": counts,
        "layers": layers,
        **extra,
    }
