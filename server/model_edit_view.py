"""Read an edited ROI through the V1 scene, pick and grid query conventions."""

from collections import defaultdict
from functools import cached_property

import numpy as np

from datahub import graph, seismic, voxels
from datahub.common import COLORS, KEYS, NAMES, sample_indices
from datahub.scenes import allocate, layer
from .model_edit_geometry import pair, require
from .model_edits import page, blocker
from .store import Fault


DERIVED_RESOURCES = {
    "/data/dynamic",
    "/data/series",
    "/data/measurements",
    "/data/compare",
    "/data/vtp",
}
INDEPENDENT_RESOURCES = {
    "/data/slice",
    "/data/histogram",
    "/data/point",
    "/data/attribute",
}
STATUS_COLOR = {"candidate": "#D6A444", "closed": "#788896"}


class VersionView:
    def __init__(self, model, state):
        self.model = model
        self.state = state
        self.mid = model["id"]
        self.source = "edit-snapshot:" + model["manifest"]["snapshot_sha256"]
        self.metadata = {**state.meta, "id": self.mid}
        self.path = state.source.path
        self.attrs = state.source.attrs

    @cached_property
    def node_centers(self):
        return {
            nid: cells.mean(axis=0)[[1, 0, 2]]
            for nid, cells in self.state.locations.items()
        }

    @cached_property
    def indexed_centers(self):
        result = np.full((self.state.next_node - 1, 3), np.nan)
        for nid, center in self.node_centers.items():
            result[nid - 1] = center
        return result

    @cached_property
    def adjacency(self):
        adjacency = defaultdict(list)
        for e in self.state.edges.values():
            if self.state.effective(e):
                adjacency[e["src"]].append(e["dst"])
                adjacency[e["dst"]].append(e["src"])
        return adjacency

    @cached_property
    def components(self):
        components = {}
        for nid, node in self.state.nodes.items():
            if node["status"] != "active" or nid in components:
                continue
            components[nid] = nid
            queue = [nid]
            while queue:
                for neighbor in self.adjacency[queue.pop()]:
                    if neighbor not in components:
                        components[neighbor] = nid
                        queue.append(neighbor)
        return components

    def array(self, group, key):
        # Expose the edited labels to the V1 voxel surface formatter.
        if group != self.mid:
            return self.state.source.array(group, key)
        if key == "labels":
            return self.state.owner
        if key == "xyz":
            return self.indexed_centers
        size = self.state.next_node - 1
        if key in ("type", "voxels"):
            result = np.zeros(size, dtype="i4")
            for nid, cells in self.state.locations.items():
                result[nid - 1] = (
                    NAMES.index(self.state.nodes[nid]["kind"])
                    if key == "type"
                    else len(cells)
                )
            return result
        reducer = {"min_il_xl_k": np.min, "max_il_xl_k": np.max}[key]
        result = np.zeros((size, 3), dtype="i4")
        for nid, cells in self.state.locations.items():
            result[nid - 1] = reducer(cells, axis=0)
        return result

    def present(self, key):
        return self.state.source.present(key)

    def node_id(self, raw):
        try:
            nid = int(raw)
        except (ValueError, TypeError, OverflowError):
            raise Fault(
                422, "EDIT_QUERY", "Supply a positive integer node ID"
            ) from None
        require(
            nid in self.state.nodes,
            "EDIT_NODE",
            "Node is absent from the selected version",
            404,
        )
        return nid

    def edge_id(self, raw):
        require(isinstance(raw, str) and raw, "EDIT_QUERY", "Supply an edge ID")
        require(
            raw in self.state.edges,
            "EDIT_EDGE",
            "Edge is absent from the selected version",
            404,
        )
        return raw

    def node_summary(self, nid):
        n = self.state.nodes[nid]
        x, y, z = self.node_centers[nid].tolist()
        return {
            "id": nid,
            "model": self.mid,
            "kind": n["kind"],
            "status": n["status"],
            "xyz": [x, y, z],
            "il": y,
            "xl": x,
            "k": z,
            "voxel_count": len(self.state.locations[nid]),
            "component": self.components.get(nid),
            "degree": len(self.adjacency[nid]),
        }

    def node(self, nid):
        pts = self.state.locations[nid]
        sums = {}
        p_raw = None
        for key in KEYS:
            values, source = seismic.at_reference(self, key, pts, self.metadata)
            suspect = (values < 0) if key == "M" else np.zeros(len(values), dtype=bool)
            valid = np.isfinite(values) & ~suspect
            count = int(valid.sum())
            total = float(values[valid].sum()) if count else None
            sums[key] = {
                "raw_sum": total,
                "valid_count": count,
                "mean": total / count if count else None,
                "coverage": count / len(pts),
                "suspect_count": int(suspect.sum()),
                "source": source,
            }
            if key == "P":
                p_raw = total
        pv = self.state.nodes[nid]["parameters"].get("PV")
        return {
            **self.node_summary(nid),
            "domain": "native_index",
            "physical_status": "index_only",
            "source": self.source,
            "node_source": self.source,
            "attributes": sums,
            "p_raw": p_raw,
            "pv": None,
            "parameters": self.state.nodes[nid]["parameters"],
            "PV": pv,
            "roi_boundary": bool(
                np.any(
                    (pts == self.state.origin)
                    | (pts == self.state.origin + self.state.owner.shape - 1)
                )
            ),
            "min_il_xl_k": pts.min(axis=0).tolist(),
            "max_il_xl_k": pts.max(axis=0).tolist(),
        }

    def edge_summary(self, eid):
        e = self.state.edges[eid]
        rows = self.state.interfaces[pair(e["src"], e["dst"])]
        faces = np.bincount([r[0] for r in rows], minlength=3).tolist()
        return {
            **e,
            "face_total": len(rows),
            "faces": faces,
            "active": self.state.effective(e),
            "id": eid,
            "model": self.mid,
        }

    def found(self, q, nodes):
        options = self.state.nodes if nodes else self.state.edges
        kind, status = q.get("kind"), q.get("status")
        if kind:
            require(
                kind
                in ((*NAMES[1:], "W") if nodes else ("flow", "exchange", "completion")),
                "EDIT_QUERY",
                "Unknown graph kind",
            )
        if status:
            require(
                status
                in (
                    ("candidate", "active")
                    if nodes
                    else ("candidate", "active", "closed")
                ),
                "EDIT_QUERY",
                "Unknown graph status",
            )
        ids = sorted(
            key
            for key, x in options.items()
            if (not kind or x["kind"] == kind) and (not status or x["status"] == status)
        )
        if not nodes and "node" in q:
            nid = self.node_id(q["node"])
            ids = [
                key for key in ids if nid in (options[key]["src"], options[key]["dst"])
            ]
        if nodes and "component" in q:
            component = self.node_id(q["component"])
            ids = [key for key in ids if self.components.get(key) == component]
        if "id" in q:
            key = self.node_id(q["id"]) if nodes else self.edge_id(q["id"])
            ids = [i for i in ids if i == key]
        result = page(ids, q, default=50, maximum=500)
        describe = self.node_summary if nodes else self.edge_summary
        return {
            "model": self.mid,
            **result,
            "items": [describe(key) for key in result["items"]],
        }

    def ownership(self, q):
        nid = self.node_id(q.get("id"))
        require(
            "other" not in q,
            "EDIT_VERSION_BINDING",
            "Use the version's mappings endpoint for parent–child ownership comparisons",
            409,
        )
        result = page(self.state.locations[nid], q)
        return {
            "id": nid,
            "model": self.mid,
            "source": self.source,
            "domain": "native_index",
            "coordinate_order": ["IL", "XL", "k"],
            **result,
            "items": result["items"].tolist(),
        }

    def voxel(self, q):
        original = voxels.voxel(self.state.source, self.state.meta, q)
        ijk = np.array([original[key] for key in ("il", "xl", "k")])
        nid = int(self.state.owner[tuple(ijk - self.state.origin)])
        return {
            **original,
            "model": self.mid,
            "label": nid,
            "owner": nid or None,
            "source": self.source,
            "node": self.node_summary(nid) if nid else None,
        }

    def edge(self, eid):
        e = self.edge_summary(eid)
        stats = voxels.face_attributes(self, self.metadata, e, self.state.faces(e))
        return {
            **e,
            **stats,
            "domain": "native_index",
            "source": self.source,
            "physical_status": "index_only",
            "transmissibility": None,
        }

    @staticmethod
    def face_item(eid, lower, axes, src, dst, idx):
        axis = int(axes[idx])
        return {
            "id": voxels.face_id(eid, axis, lower[idx]),
            "axis": voxels.FACE_AXES[axis],
            "lower": lower[idx].tolist(),
            "src_voxel": src[idx].tolist(),
            "dst_voxel": dst[idx].tolist(),
        }

    def contact(self, eid, q):
        edge = self.edge(eid)
        geometry = self.state.faces(edge)
        src, dst = voxels.face_sides(geometry)
        lower, axes, _ = geometry
        p = page(range(len(axes)), q, default=80)
        return {
            **edge,
            "face_counts": edge["faces"],
            **p,
            "items": [
                self.face_item(eid, lower, axes, src, dst, i) for i in p["items"]
            ],
        }

    def face(self, q):
        key = q.get("id", "")
        parts = key.split("|")
        require(
            len(parts) == 3 and parts[1] in voxels.FACE_AXES,
            "EDIT_QUERY",
            "Invalid face ID",
        )
        eid = self.edge_id(parts[0])
        e = self.edge_summary(eid)
        geometry = self.state.faces(e)
        lower, axes, _ = geometry
        matches = [
            i
            for i, a in enumerate(axes)
            if voxels.face_id(eid, int(a), lower[i]) == key
        ]
        require(
            len(matches) == 1,
            "EDIT_FACE",
            "Face is absent from the selected version",
            404,
        )
        src, dst = voxels.face_sides(geometry)
        idx = matches[0]
        return {
            **e,
            "edge": eid,
            **self.face_item(eid, lower, axes, src, dst, idx),
            "source": self.source,
            "src_attributes": voxels.raw_point(self, self.metadata, src[idx]),
            "dst_attributes": voxels.raw_point(self, self.metadata, dst[idx]),
        }

    def network(self, q, limit):
        kinds = (*NAMES[1:], "flow", "exchange", "W", "completion")
        selected = q.get("kind")
        require(
            not selected or selected in kinds, "EDIT_QUERY", "Unknown graph layer kind"
        )
        pinned_node = self.node_id(q["node"]) if "node" in q else None
        pinned_edge = self.edge_id(q["edge"]) if "edge" in q else None
        pinned_nodes = [pinned_node] if pinned_node else []
        if pinned_edge:
            pinned_nodes += [self.state.edges[pinned_edge][k] for k in ("src", "dst")]
        groups = defaultdict(list)
        for nid, x in self.state.nodes.items():
            groups[("points", x["kind"], x["status"])].append(nid)
        for eid, x in self.state.edges.items():
            status = (
                x["status"]
                if x["status"] != "active" or self.state.effective(x)
                else "candidate"
            )
            groups[("lines", x["kind"], status)].append(eid)
        groups = {
            key: items
            for key, items in groups.items()
            if not selected or key[1] == selected
        }
        budgets = allocate([len(items) for items in groups.values()], limit)
        result = []
        for (primitive, kind, status), items, budget in zip(
            groups, groups.values(), budgets
        ):
            if not budget:
                continue
            pinned = pinned_nodes if primitive == "points" else [pinned_edge]
            ids = list(dict.fromkeys(i for i in pinned if i in items))[:budget]
            rest = [i for i in items if i not in ids]
            ids.extend(rest[i] for i in sample_indices(len(rest), budget - len(ids)))
            if primitive == "points":
                xyz = [self.node_centers[i] for i in ids]
            else:
                xyz = [
                    [
                        self.node_centers[self.state.edges[i][key]]
                        for key in ("src", "dst")
                    ]
                    for i in ids
                ]
            name = kind if status == "active" else f"{kind} · {status}"
            result.append(
                layer(
                    name,
                    primitive,
                    kind,
                    self.mid,
                    xyz,
                    ids,
                    color=STATUS_COLOR.get(status),
                    status=status,
                )
            )
        return result

    def units(self, q, limit):
        kind = {"M": "M_v"}.get(q.get("kind"), q.get("kind"))
        require(
            kind is None or kind in (*NAMES[1:], "W"), "EDIT_QUERY", "Unknown unit kind"
        )
        raw = q.get("node", q.get("id"))
        if raw is not None:
            nid = self.node_id(raw)
            require(
                kind is None or kind == self.state.nodes[nid]["kind"],
                "EDIT_QUERY",
                "Selected node differs from kind filter",
            )
        else:
            choices = [
                i for i, n in self.state.nodes.items() if not kind or n["kind"] == kind
            ]
            if not choices:
                return [], {
                    "status": "blocked_data",
                    "reason": "No owner in the selected class",
                }
            nid = max(choices, key=lambda i: len(self.state.locations[i]))
        geom = voxels.object_surface(self, self.metadata, nid)
        part = voxels.surface_layer(
            self, self.metadata, nid, geom, (limit + 1) // 2, "体素", 1.0
        )
        return [part] if part else [], {
            "node": nid,
            "voxel_count": len(self.state.locations[nid]),
            "surface_faces": len(geom[0]),
        }

    def contacts(self, q, limit):
        kind = q.get("kind")
        eid = q.get("edge", q.get("id"))
        require(
            kind in (None, "flow", "exchange"), "EDIT_QUERY", "Unknown contact kind"
        )
        if eid is None:
            eid = next(
                (
                    key
                    for key, e in self.state.edges.items()
                    if not kind or e["kind"] == kind
                ),
                None,
            )
            if eid is None:
                return [], {
                    "status": "blocked_data",
                    "reason": "No edge in the selected class",
                }
        e = self.edge_summary(self.edge_id(eid))
        require(
            kind is None or kind == e["kind"],
            "EDIT_QUERY",
            "Selected edge differs from kind filter",
        )
        lower, axes, flipped = self.state.faces(e)
        src = voxels.object_surface(self, self.metadata, e["src"], other=e["dst"])
        dst = voxels.object_surface(self, self.metadata, e["dst"], other=e["src"])
        b0, b1, b2 = allocate([len(lower), len(src[0]), len(dst[0])], (limit + 1) // 2)
        ids = sample_indices(len(lower), b0)
        layers = [
            voxels.surface_layer(
                self, self.metadata, e["src"], src, b1, "端点 A", 0.42
            ),
            voxels.surface_layer(
                self, self.metadata, e["dst"], dst, b2, "端点 B", 0.42
            ),
        ]
        if len(ids):
            a = axes[ids]
            centers = lower[ids] + voxels.EYE[a] * 0.5
            keys = [
                voxels.face_id(eid, int(axis), coord)
                for axis, coord in zip(a, lower[ids])
            ]
            layers.append(
                layer(
                    "共享接触面",
                    "triangles",
                    "contact_face",
                    self.mid,
                    voxels.face_vertices(centers, a, np.where(flipped[ids], -1, 1)),
                    [k for k in keys for _ in range(2)],
                    color=COLORS["face"],
                    edge=eid,
                    pick="face",
                )
            )
        return [x for x in layers if x], {
            "edge": eid,
            "src": e["src"],
            "dst": e["dst"],
            "status": e["status"],
            "face_counts": e["faces"],
            "face_total": len(lower),
        }

    def scene(self, q):
        view = q.get("view", "network")
        if view in ("dynamic", "fine", "coarse") or any(
            key in q for key in ("case", "run", "run_id", "step")
        ):
            self.invalidated()
        require(
            view in ("network", "units", "contacts"),
            "EDIT_QUERY",
            "Edited scenes support network, units and contacts",
        )
        limit = page((), q, default=3600, maximum=18000)["limit"]
        counts = self.state.stats()
        if view == "network":
            layers, extra = self.network(q, limit), {}
        else:
            layers, extra = (self.units if view == "units" else self.contacts)(q, limit)
            if limit % 2 and sum(len(x["ids"]) for x in layers) > limit:
                last = layers[-1]
                last["ids"].pop()
                last["xyz"] = last["xyz"][:-9]
        for name, primitive in (
            ("displayed_points", "points"),
            ("displayed_lines", "lines"),
            ("displayed_triangles", "triangles"),
        ):
            counts[name] = sum(
                len(x["ids"]) for x in layers if x["primitive"] == primitive
            )
        counts["displayed"] = sum(len(x["ids"]) for x in layers)
        counts["limit"] = limit
        return {
            "view": view,
            "model": self.mid,
            "model_version_id": self.mid,
            "namespace": self.state.meta["id"],
            "domain": "native_index",
            "xyz_order": ["XL", "IL", "k"],
            "k_positive": "down",
            "zMode": "native-k",
            "axes": ["XL", "IL", "k"],
            "source": self.source,
            "counts": counts,
            "layers": layers,
            "data_kind": "real_index",
            "roi": self.state.meta["roi"],
            "block": self.state.meta["block"],
            **extra,
        }

    def invalidated(self):
        raise Fault(
            409,
            "EDIT_RESULT_INVALIDATED",
            "The prior model's solver outputs and derived views are incompatible with this version",
            [
                blocker(
                    "MODEL_BINDING",
                    "No solver or derived graph is registered for this edited geometry",
                    "Verified child-version inputs and result manifest",
                )
            ],
        )

    def dispatch(self, path, q):
        if path in DERIVED_RESOURCES:
            self.invalidated()
        if path in INDEPENDENT_RESOURCES:
            return None
        try:
            if path == "/data/scene":
                return self.scene(q)
            if path == "/data/model":
                return {
                    **{
                        k: self.state.meta[k]
                        for k in ("roi", "block", "origin", "shape", "bounds", "labels")
                    },
                    "id": self.mid,
                    "namespace": self.state.meta["id"],
                    "source": self.source,
                    "node_source": self.source,
                    "edges_source": self.source,
                    "data_kind": "real_index",
                    "domain": "native_index",
                    "stage": "index_only",
                    "counts": self.state.stats(),
                    "manifest": self.model["manifest"],
                }
            if path == "/data/nodes" or path == "/data/edges":
                return self.found(q, path == "/data/nodes")
            if path == "/data/node":
                return self.node(self.node_id(q.get("id")))
            if path == "/data/edge":
                return self.edge(self.edge_id(q.get("id")))
            if path == "/data/ownership":
                return self.ownership(q)
            if path == "/data/voxel":
                return self.voxel(q)
            if path == "/data/face":
                return self.face(q)
            if path == "/data/contact":
                return self.contact(self.edge_id(q.get("id")), q)
        except (ValueError, IndexError, TypeError, OverflowError) as e:
            raise Fault(422, "EDIT_QUERY", str(e)) from e
        return None
