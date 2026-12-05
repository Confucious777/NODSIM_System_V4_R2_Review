"""Owner-constrained editing of the registered Yingmai ROI partitions."""

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import math

import numpy as np

from datahub import graph, voxels
from datahub.common import NAMES, ROIS
from .store import Fault, dumps, sha

NAMESPACES = tuple(
    f"{roi}__{partition}" for roi in ROIS for partition in ("baseline", "block16")
)
DEFAULT_NAMESPACE = "fault_track__baseline"
PARAMETER_UNITS = {"PV": "m3", "Tflow": "m3", "Tex": "m3", "WI": "m3"}


def require(ok, code, message, status=422):
    if not ok:
        raise Fault(status, code, message)


def text(value, field, limit=2000):
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= limit,
        "EDIT_INPUT",
        f"{field} requires nonempty text (max {limit} characters)",
    )
    value = value.strip()
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as e:
        raise Fault(422, "EDIT_INPUT", f"{field} must be valid Unicode text") from e
    return value


def fields(value, allowed):
    require(isinstance(value, dict), "EDIT_INPUT", "Expected a JSON object")
    unknown = set(value) - set(allowed)
    require(
        not unknown,
        "EDIT_INPUT",
        "Unrecognized edit fields: " + ", ".join(sorted(unknown)),
    )


def number(value, field):
    require(
        type(value) in (float, int),
        "EDIT_PARAMETER",
        f"{field} must be a positive finite number",
    )
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    require(
        math.isfinite(value) and value > 0,
        "EDIT_PARAMETER",
        f"{field} must be a positive finite number",
    )
    return value


def json_hash(value):
    return sha(dumps(value).encode("utf-8"))


def array_hash(value):
    return hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest()


def pair(a, b):
    return (a, b) if a < b else (b, a)


class Geometry:
    def __init__(self, source, metadata, owner, records):
        self.source = source
        self.meta = metadata
        self.owner = owner
        self.nodes = {int(key): rec for key, rec in records["nodes"].items()}
        self.edges = records["edges"]
        self.next_node = records["next_node"]
        self.next_edge = records["next_edge"]
        self._locations = self._interfaces = None

    @classmethod
    def baseline(cls, db, namespace):
        m = db.model(namespace)
        owner = np.array(voxels.grid(db, m, "labels"), dtype="<i4", copy=True)
        semantic = voxels.grid(db, m, "classes")
        types = db.array(namespace, "type")
        lut = np.r_[0, types]
        require(
            owner.shape == tuple(m["shape"]) == semantic.shape
            and owner.min() >= 0
            and owner.max() <= len(types)
            and np.array_equal(lut[owner], semantic)
            and np.array_equal(
                np.bincount(owner.ravel())[1:], db.array(namespace, "voxels")
            ),
            "EDIT_SOURCE",
            "Original owner, class and node inventories disagree",
            409,
        )
        nodes = {
            str(i): {"kind": NAMES[int(code)], "status": "active", "parameters": {}}
            for i, code in enumerate(types, 1)
        }
        edges = {}
        obj = cls(
            db,
            m,
            owner,
            {
                "nodes": nodes,
                "edges": edges,
                "next_node": len(types) + 1,
                "next_edge": 1 + max(m["counts"]["flow"], m["counts"]["exchange"]),
            },
        )
        for i in range(m["counts"]["edges"]):
            e = graph.summary_edge(db, m, i)
            positions = obj.interfaces.get(pair(e["src"], e["dst"]), ())
            require(
                len(positions) == e["face_total"]
                and np.bincount([r[0] for r in positions], minlength=3).tolist()
                == e["faces"],
                "EDIT_SOURCE",
                "Registered edge faces disagree with ROI owner",
                409,
            )
            edges[e["id"]] = {
                "kind": e["kind"],
                "src": e["src"],
                "dst": e["dst"],
                "status": "active",
                "parameters": {},
            }
        return obj

    def records(self):
        return {
            "nodes": {str(k): v for k, v in self.nodes.items()},
            "edges": self.edges,
            "next_node": self.next_node,
            "next_edge": self.next_edge,
        }

    @property
    def origin(self):
        return np.asarray(self.meta["origin"])

    @property
    def locations(self):
        if self._locations is None:
            cells = np.argwhere(self.owner > 0)
            ids = self.owner[tuple(cells.T)]
            order = np.argsort(ids, kind="stable")
            unique, starts = np.unique(ids[order], return_index=True)
            groups = np.split(cells[order] + self.origin, starts[1:])
            self._locations = dict(zip(map(int, unique), groups))
        return self._locations

    @property
    def interfaces(self):
        if self._interfaces is None:
            result = defaultdict(list)
            for axis in range(3):
                lo = [slice(None)] * 3
                hi = lo.copy()
                lo[axis], hi[axis] = slice(None, -1), slice(1, None)
                left, right = self.owner[tuple(lo)], self.owner[tuple(hi)]
                for loc in np.argwhere(
                    (left > 0) & (right > 0) & (left != right)
                ).tolist():
                    a, b = int(left[tuple(loc)]), int(right[tuple(loc)])
                    result[pair(a, b)].append((axis, *loc, a))
            self._interfaces = result
        return self._interfaces

    def faces(self, edge):
        face_rows = np.asarray(
            self.interfaces[pair(edge["src"], edge["dst"])], dtype="i4"
        )
        return (
            face_rows[:, 1:4] + self.origin,
            face_rows[:, 0],
            face_rows[:, 4] != edge["src"],
        )

    def effective(self, edge):
        return edge["status"] == "active" and all(
            self.nodes[edge[k]]["status"] == "active" for k in ("src", "dst")
        )

    def stats(self):
        sizes = np.bincount(self.owner.ravel(), minlength=self.next_node)
        classes = Counter()
        for nid, n in self.nodes.items():
            classes[n["kind"]] += int(sizes[nid])
        return {
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "flow": sum(x["kind"] == "flow" for x in self.edges.values()),
            "exchange": sum(x["kind"] == "exchange" for x in self.edges.values()),
            "assigned": int(self.owner.size - sizes[0]),
            "unassigned": int(sizes[0]),
            "class_voxels": dict(classes),
            "active_nodes": sum(n["status"] == "active" for n in self.nodes.values()),
            "active_edges": sum(self.effective(e) for e in self.edges.values()),
            "active_voxels": sum(
                int(sizes[k]) for k, n in self.nodes.items() if n["status"] == "active"
            ),
            "candidate_voxels": sum(
                int(sizes[k])
                for k, n in self.nodes.items()
                if n["status"] == "candidate"
            ),
        }

    def fingerprints(self):
        geometry_hash = json_hash(
            {
                "origin": self.meta["origin"],
                "shape": self.meta["shape"],
                "owner": array_hash(self.owner),
                "node_kinds": {str(k): v["kind"] for k, v in self.nodes.items()},
                "edges": {
                    k: [v["kind"], v["src"], v["dst"]] for k, v in self.edges.items()
                },
            }
        )
        return {
            "geometry_hash": geometry_hash,
            "physics_hash": json_hash(
                {"geometry_hash": geometry_hash, "records": self.records()}
            ),
        }

    def node_id(self, value):
        require(
            type(value) is int and value in self.nodes,
            "EDIT_NODE",
            "Unknown node in the selected model geometry",
        )
        return value

    def edge_id(self, value):
        require(
            isinstance(value, str) and value in self.edges,
            "EDIT_EDGE",
            "Unknown edge in the selected model geometry",
        )
        return value

    def add_edge(self, kind, a, b, status, parents=()):
        eid = f"{kind}:{self.next_edge}"
        self.next_edge += 1
        self.edges[eid] = {
            "kind": kind,
            "src": a,
            "dst": b,
            "status": status,
            "parameters": {},
            "parent_edges": list(parents),
        }
        return eid

    def repartition(self, remove, groups):
        require(
            all("PV" not in self.nodes[n]["parameters"] for n in remove),
            "EDIT_INVENTORY",
            "Repartitioning this node requires a sourced per-cell PV allocation",
            409,
        )
        before_nodes = {
            str(nid): {
                **deepcopy(self.nodes[nid]),
                "voxel_count": len(self.locations[nid]),
            }
            for nid in remove
        }
        old = {}
        for eid, edge in self.edges.items():
            if {edge["src"], edge["dst"]}.intersection(remove):
                geometry = self.faces(edge)
                old[eid] = (
                    {
                        **deepcopy(edge),
                        "faces": np.bincount(geometry[1], minlength=3).tolist(),
                    },
                    geometry,
                )
        status = (
            "active"
            if all(self.nodes[k]["status"] == "active" for k in remove)
            else "candidate"
        )
        kind = self.nodes[remove[0]]["kind"]
        for nid in remove:
            del self.nodes[nid]
        ids = []
        for points in groups:
            n = self.next_node
            self.next_node += 1
            self.owner[tuple((points - self.origin).T)] = n
            self.nodes[n] = {"kind": kind, "status": status, "parameters": {}}
            ids.append(n)
        self._locations = self._interfaces = None
        # Transfer only the original interfaces. No edge is inferred between new split siblings.
        transfers = defaultdict(set)
        for eid, (edge, (lower, axes, _)) in old.items():
            del self.edges[eid]
            local = lower - self.origin
            upper = local + voxels.EYE[axes]
            for a, b in zip(
                self.owner[tuple(local.T)].tolist(), self.owner[tuple(upper.T)].tolist()
            ):
                if a != b:
                    transfers[(edge["kind"], *pair(a, b))].add(eid)
        created = {}
        for (edge_kind, a, b), parents in sorted(transfers.items()):
            # Keep closure if any source was closed. Changed contacts always need review.
            closed = any(old[eid][0]["status"] == "closed" for eid in parents)
            eid = self.add_edge(
                edge_kind, a, b, "closed" if closed else "candidate", sorted(parents)
            )
            if closed:
                self.edges[eid]["before_close"] = "candidate"
            faces = self.faces(self.edges[eid])[1]
            created[eid] = {
                **deepcopy(self.edges[eid]),
                "faces": np.bincount(faces, minlength=3).tolist(),
            }
        return (
            {
                "node_ids": remove,
                "nodes": before_nodes,
                "edges": {k: x[0] for k, x in old.items()},
            },
            {
                "node_ids": ids,
                "nodes": {
                    str(nid): {**deepcopy(self.nodes[nid]), "voxel_count": len(group)}
                    for nid, group in zip(ids, groups)
                },
                "edges": created,
            },
        )

    def merge(self, op):
        fields(op, (*COMMON, "node_ids"))
        vals = op.get("node_ids")
        require(
            isinstance(vals, list) and 2 <= len(vals) <= 128,
            "EDIT_MERGE",
            "Supply 2–128 node IDs",
        )
        ids = [self.node_id(n) for n in vals]
        require(len(set(ids)) == len(ids), "EDIT_MERGE", "Select unique owners")
        require(
            len({self.nodes[n]["kind"] for n in ids}) == 1,
            "EDIT_CLASS",
            "Merge requires one original semantic class",
        )
        connected = {ids[0]}
        while True:
            next_ids = {
                b for b in ids if any(pair(a, b) in self.interfaces for a in connected)
            } | connected
            if next_ids == connected:
                break
            connected = next_ids
        require(
            len(connected) == len(ids),
            "EDIT_MERGE",
            "Selected owners must touch by native voxel faces",
        )
        return self.repartition(ids, [np.concatenate([self.locations[n] for n in ids])])

    def split(self, op):
        fields(op, (*COMMON, "node_id", "axis", "index", "groups"))
        nid = self.node_id(op.get("node_id"))
        coords = self.locations[nid]
        if "groups" not in op:
            axis, cut = op.get("axis"), op.get("index")
            require(
                axis in ("il", "xl", "k") and type(cut) is int,
                "EDIT_SPLIT",
                "Split requires a native axis and integer index",
            )
            selected = coords[:, ("il", "xl", "k").index(axis)] < cut
            groups = [coords[selected], coords[~selected]]
        else:
            parts = op["groups"]
            require(
                "axis" not in op
                and "index" not in op
                and isinstance(parts, list)
                and 2 <= len(parts) <= 128,
                "EDIT_SPLIT",
                "Supply either a cut or 2–128 explicit groups",
            )
            remaining = set(map(tuple, coords.tolist()))
            groups = []
            for part in parts:
                require(
                    isinstance(part, list) and 0 < len(part) <= len(remaining),
                    "EDIT_SPLIT",
                    "Invalid split group size",
                )
                for cell in part:
                    require(
                        isinstance(cell, list)
                        and len(cell) == 3
                        and all(type(v) is int for v in cell),
                        "EDIT_SPLIT",
                        "A cell must contain integer IL, XL, k coordinates",
                    )
                    key = tuple(cell)
                    require(
                        key in remaining,
                        "EDIT_OWNER",
                        "A split cell is duplicated, outside the ROI, or not owned by this node",
                    )
                    remaining.remove(key)
                groups.append(np.asarray(part, dtype="i4"))
            require(
                not remaining,
                "EDIT_OWNER",
                "The groups must include every cell of the original owner",
            )
        require(
            all(len(g) for g in groups), "EDIT_SPLIT", "Every group must be nonempty"
        )
        return self.repartition([nid], groups)

    def node_status(self, op):
        fields(op, (*COMMON, "node_id", "status"))
        n = self.nodes[self.node_id(op.get("node_id"))]
        status = op.get("status")
        require(
            status in ("active", "candidate"),
            "EDIT_STATUS",
            "Node status must be active or candidate",
        )

        def summary():
            return {
                **deepcopy(n),
                "active_incident_edges": sorted(
                    eid
                    for eid, edge in self.edges.items()
                    if op["node_id"] in (edge["src"], edge["dst"])
                    and self.effective(edge)
                ),
            }

        before = summary()
        n["status"] = status
        return before, summary()

    def candidate(self, op):
        fields(op, (*COMMON, "src", "dst", "kind"))
        a, b = pair(self.node_id(op.get("src")), self.node_id(op.get("dst")))
        require(
            a != b and (a, b) in self.interfaces,
            "EDIT_INTERFACE",
            "A candidate requires shared faces between distinct owners",
        )
        require(
            not any(pair(e["src"], e["dst"]) == (a, b) for e in self.edges.values()),
            "EDIT_DUPLICATE",
            "This interface already has an edge record",
        )
        rock = {self.nodes[a]["kind"], self.nodes[b]["kind"]}
        require(
            bool(rock.intersection({"C", "F"})),
            "EDIT_CLASS",
            "Matrix-to-matrix edges are outside the registered edge rules",
        )
        kind = "flow" if rock <= {"C", "F"} else "exchange"
        require(
            op.get("kind", kind) == kind,
            "EDIT_CLASS",
            f"The original endpoint classes require {kind}",
        )
        eid = self.add_edge(kind, a, b, "candidate")
        return None, {
            "id": eid,
            **deepcopy(self.edges[eid]),
            "face_total": len(self.interfaces[(a, b)]),
        }

    def edge_status(self, op):
        fields(
            op,
            (
                (*COMMON, "edge_id", "status", "approved")
                if op["op"] == "set_edge_status"
                else (*COMMON, "edge_id", "approved")
            ),
        )
        e = self.edges[self.edge_id(op.get("edge_id"))]
        before = deepcopy(e)
        status = op.get("status") if op["op"] == "set_edge_status" else "closed"
        if op["op"] == "restore_edge":
            require(
                e["status"] == "closed",
                "EDIT_STATUS",
                "Only a closed edge can be restored",
            )
            status = e["before_close"]
        require(
            status in ("active", "candidate", "closed"),
            "EDIT_STATUS",
            "Edge status must be active, candidate or closed",
        )
        if status != "candidate" or e["status"] == "closed":
            require(
                op.get("approved") is True,
                "EDIT_APPROVAL",
                "A closure, activation or restoration requires explicit approval",
            )
        if status == "closed" and e["status"] != "closed":
            e["before_close"] = e["status"]
        if status != "closed":
            e.pop("before_close", None)
        e["status"] = status
        return before, deepcopy(e)

    def parameter(self, op):
        fields(
            op,
            (
                *COMMON,
                "node_id",
                "edge_id",
                "parameter",
                "value",
                "unit",
                "bounds",
                "source",
            ),
        )
        name = op.get("parameter")
        require(
            isinstance(name, str) and name in PARAMETER_UNITS,
            "EDIT_PARAMETER",
            "Unknown parameter",
        )
        unit = op.get("unit")
        require(
            unit == PARAMETER_UNITS[name],
            "EDIT_PARAMETER",
            f"{name} unit must be {PARAMETER_UNITS[name]}",
        )
        source = text(op.get("source"), "source")
        bounds = op.get("bounds")
        require(
            isinstance(bounds, list) and len(bounds) == 2,
            "EDIT_PARAMETER",
            "Supply positive [min,max] bounds",
        )
        low, high = map(lambda x: number(x, "bound"), bounds)
        value = number(op.get("value"), "value")
        require(
            low < high and low <= value <= high,
            "EDIT_PARAMETER",
            "Value must be within its declared bounds",
        )
        if name == "PV":
            require("edge_id" not in op, "EDIT_PARAMETER", "PV targets an owner node")
            obj = self.nodes[self.node_id(op.get("node_id"))]
        else:
            require(
                "node_id" not in op, "EDIT_PARAMETER", "This parameter targets an edge"
            )
            if name == "WI" and not any(
                e["kind"] == "completion" for e in self.edges.values()
            ):
                raise Fault(
                    409,
                    "EDIT_COMPLETION",
                    "WI requires a registered completion in this ROI",
                )
            obj = self.edges[self.edge_id(op.get("edge_id"))]
            target = {"Tflow": "flow", "Tex": "exchange", "WI": "completion"}[name]
            require(
                obj["kind"] == target,
                "EDIT_PARAMETER",
                f"{name} requires a {target} edge",
            )
        rec = {
            "value": value,
            "unit": unit,
            "bounds": [low, high],
            "source": source,
            "status": "manual_unverified",
        }
        before = obj["parameters"].get(name)
        obj["parameters"][name] = rec
        return before, rec

    def apply(self, operations):
        events = []
        methods = {
            "merge": self.merge,
            "split": self.split,
            "set_node_status": self.node_status,
            "add_edge_candidate": self.candidate,
            "set_edge_status": self.edge_status,
            "close_edge": self.edge_status,
            "restore_edge": self.edge_status,
            "set_parameter": self.parameter,
        }
        for i, op in enumerate(operations, 1):
            require(
                isinstance(op, dict), "EDIT_INPUT", "Each operation must be an object"
            )
            key = op.get("op")
            require(
                isinstance(key, str) and key in methods,
                "EDIT_OPERATION",
                "Unsupported manual edit operation",
            )
            reason, evidence = text(op.get("reason"), "reason"), text(
                op.get("evidence"), "evidence"
            )
            before, after = methods[key](op)
            require(
                before != after,
                "EDIT_NO_CHANGE",
                "Operation does not change this draft",
            )
            events.append(
                {
                    "seq": i,
                    "op": key,
                    "reason": reason,
                    "evidence": evidence,
                    "target": {
                        k: op[k]
                        for k in (
                            "node_id",
                            "node_ids",
                            "edge_id",
                            "src",
                            "dst",
                            "parameter",
                        )
                        if k in op
                    },
                    "before": before,
                    "after": after,
                }
            )
        return events

    def mapping(self, original):
        base_labels = voxels.grid(self.source, self.meta, "labels")
        require(
            np.array_equal(original > 0, self.owner > 0),
            "EDIT_OWNER",
            "Assigned ROI domain changed",
            409,
        )
        index = base_labels > 0
        semantic_original = voxels.grid(self.source, self.meta, "classes")[index]
        lut = np.zeros(self.next_node, "u1")
        for nid, node in self.nodes.items():
            lut[nid] = NAMES.index(node["kind"])
        require(
            np.array_equal(lut[self.owner[index]], semantic_original),
            "EDIT_CLASS",
            "Original cell semantics changed",
            409,
        )
        ids, counts = np.unique(
            np.column_stack([original[index], self.owner[index]]),
            axis=0,
            return_counts=True,
        )
        return [
            {"parent_id": a, "child_id": b, "voxels": n}
            for (a, b), n in zip(ids.tolist(), counts.tolist())
        ]


COMMON = ("op", "reason", "evidence")
