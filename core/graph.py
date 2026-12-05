"""Recompute the complete V1.3 graph audit and the supplementary contact alignment."""

import base64
import json
import struct
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .io import member_npy, member_npz


def require(condition, message):
    if not condition:
        raise ValueError(message)


def vtk_array(piece, query):
    element = piece.find(query)
    if element is None or element.attrib.get("format") != "binary":
        raise ValueError("Missing binary VTP array: " + query)
    data = base64.b64decode(element.text.strip(), validate=True)
    (size,) = struct.unpack_from("<I", data)
    require(size == len(data) - 4, "Invalid VTP byte count")
    dtypes = {"UInt8": "u1", "Int32": "<i4", "Float64": "<f8"}
    arr = np.frombuffer(data, dtype=dtypes[element.attrib["type"]], offset=4)
    count = int(element.attrib.get("NumberOfComponents", "1"))
    return arr.reshape(-1, count) if count > 1 else arr


def inspect_graph(config, assets, out, emit):
    with zipfile.ZipFile(assets["legacy_v13_archive"]) as archive:
        prefix = "03_static_network/"
        expected = json.loads(archive.read(prefix + "metrics.json"))
        candidates = member_npz(archive, prefix + "edges.npz")
        flow, exchange = candidates["flow"], candidates["exchange"]
        edges = np.vstack((flow, exchange))
        piece = ET.fromstring(archive.read(prefix + "network.vtp")).find(".//Piece")
        n = int(piece.attrib["NumberOfPoints"])
        ids = vtk_array(piece, "PointData/DataArray[@Name='id']")
        types = vtk_array(piece, "PointData/DataArray[@Name='type_C1_F2_vug3_matrix4']")
        voxels = vtk_array(piece, "PointData/DataArray[@Name='voxel_count']")
        centers = vtk_array(piece, "Points/DataArray")
        lines = vtk_array(piece, "Lines/DataArray[@Name='connectivity']").reshape(-1, 2)
        offsets = vtk_array(piece, "Lines/DataArray[@Name='offsets']")
        directions = vtk_array(piece, "CellData/DataArray[@Name='face_count_IL_XL_k']")
        vertex_ids = vtk_array(piece, "Verts/DataArray[@Name='connectivity']")
        vertex_offsets = vtk_array(piece, "Verts/DataArray[@Name='offsets']")
        require(
            int(piece.attrib["NumberOfVerts"]) == n
            and np.array_equal(vertex_ids, np.arange(n))
            and np.array_equal(vertex_offsets, ids),
            "VTP vertex ownership/order differs",
        )
        cell_type = vtk_array(piece, "CellData/DataArray[@Name='type_vertex0_flow1_exchange2']")
        require(
            len(cell_type) == n + len(edges)
            and (cell_type[:n] == 0).all()
            and (cell_type[n : n + len(flow)] == 1).all()
            and (cell_type[n + len(flow) :] == 2).all(),
            "Invalid VTP cell-family alignment",
        )
        require(
            ids.shape == (n,) and np.array_equal(ids, np.arange(1, n + 1)), "VTP node IDs are not 1..n"
        )
        require(centers.shape == (n, 3) and np.isfinite(centers).all(), "Bad VTP coordinates")
        require(voxels.shape == (n,) and (voxels > 0).all(), "Invalid VTP ownership counts")
        require(
            int(piece.attrib["NumberOfLines"]) == len(edges)
            and np.array_equal(lines, edges[:, :2] - 1),
            "VTP/NPZ endpoints differ",
        )
        require(
            np.array_equal(offsets, 2 * np.arange(1, len(edges) + 1)), "Unexpected VTP line offsets"
        )
        require(np.array_equal(directions[n:], edges[:, 2:]), "VTP/NPZ face counts differ")
        require(
            np.all(edges[:, 0] < edges[:, 1]) and edges[:, :2].min() > 0 and edges[:, :2].max() <= n,
            "Invalid endpoint",
        )
        require(
            len(np.unique(edges[:, :2], axis=0)) == len(edges), "Duplicate contacts in the two families"
        )
        require((edges[:, 2:] >= 0).all() and (edges[:, 2:].sum(1) > 0).all(), "Invalid face counts")
        require(
            np.array_equal(
                np.bincount(types, minlength=5)[1:], [expected["C"], expected["F"], expected["M"], 0]
            ),
            "Node type accounting failed",
        )
        require(np.all(np.isin(types[flow[:, :2] - 1], [1, 2])), "Invalid flow edge kind")
        require(
            np.all(np.isin(types[exchange[:, :2] - 1], [3, 4]).sum(axis=1) == 1),
            "Invalid exchange edge kind",
        )
        u, v = (edges[:, :2] - 1).T
        graph = coo_matrix((np.ones(len(edges), dtype="i1"), (u, v)), shape=(n, n)).tocsr()
        cc, membership = connected_components(graph, directed=False)
        stored_membership = vtk_array(piece, "PointData/DataArray[@Name='geometric_component_id']")
        require(
            np.array_equal(membership, stored_membership),
            "VTP geometric components differ from computed graph",
        )
        degree = np.bincount(np.r_[u, v], minlength=n)
        metrics = {
            "nodes": n,
            "edges": len(edges),
            "C": int((types == 1).sum()),
            "F": int((types == 2).sum()),
            "M_vug": int((types == 3).sum()),
            "M_matrix": None,
            "W": None,
            "flow": len(flow),
            "exchange": len(exchange),
            "components": int(cc),
            "isolated": int((degree == 0).sum()),
            "isolated_voxels": int(voxels[degree == 0].sum()),
            "largest_component_nodes": int(np.bincount(membership).max()),
            "assigned_voxels": int(voxels.sum(dtype="i8")),
            "face_counts": edges[:, 2:].sum(axis=0, dtype="i8").tolist(),
            "shared_faces": int(edges[:, 2:].sum(dtype="i8")),
            "coordinate_domain": "native_index",
            "physical_status": "index_only",
        }
        for calc, key in [
            ("components", "components"),
            ("isolated", "isolated_nodes"),
            ("assigned_voxels", "assigned"),
        ]:
            require(metrics[calc] == expected[key], "Source graph check failed: " + calc)
        # Release large XML/decoded VTP data before loading the full two-sided feature table.
        del piece, directions, centers, lines, offsets, graph
        checks = {}
        for roi in ("central", "cave_peak", "fault_track"):
            base = f"04_candidates/{roi}__block16/"
            nodes = member_npz(archive, base + "nodes.npz")
            labels = member_npy(archive, base + "labels.npy")
            owned = np.bincount(labels.ravel(), minlength=len(nodes["n_voxels"]) + 1)[1:]
            require(np.array_equal(owned, nodes["n_voxels"]), "ROI voxel ownership mismatch: " + roi)
            checks[roi] = {
                "nodes": len(owned),
                "assigned": int(owned.sum()),
                "shape": list(labels.shape),
            }
        require(
            json.loads(archive.read("05_physics/physical_gate.json"))["field_solver_ready"] is False,
            "Unexpected source field gate",
        )
    emit(
        "topology_checked",
        "Verified full VTP/NPZ endpoints, face counts, components and three ROI ownership maps.",
        metrics={"nodes": n, "edges": len(edges)},
    )
    with zipfile.ZipFile(assets["contact_update_archive"]) as archive:
        features = member_npz(archive, "results/全区接触面属性.npz")
    faces = edges[:, 2:].sum(axis=1)
    require(int(features["n_flow"]) == len(flow), "Contact namespace boundary differs")
    require(
        np.array_equal(features["node_ids"], edges[:, :2])
        and np.array_equal(features["faces"], edges[:, 2:]),
        "Contact-table edge alignment failed",
    )
    require(features["attributes"].tolist() == list("DFCVPMIR"), "Unknown attribute order")
    for key in ("valid_count", "suspect_count", "raw_sum"):
        require(features[key].shape == (8, len(edges), 2), "Bad two-sided array: " + key)
    valid = features["valid_count"]
    require(np.all((valid >= 0) & (valid <= faces[None, :, None])), "Invalid face coverage")
    require(np.isfinite(features["raw_sum"]).all(), "Nonfinite face sum")
    summary = {
        "metrics": metrics,
        "roi_checks": checks,
        "edge_order": "flow then exchange, each 1-based",
        "contact_attributes": features["attributes"].tolist(),
        "field_T": None,
    }
    out.json("topology_metrics", "topology_metrics.json", summary)
    out.npz(
        "topology_membership",
        "topology_membership.npz",
        {
            "node_id": ids,
            "component": membership,
            "degree": degree,
            "isolated_node_ids": ids[degree == 0],
        },
    )
    return metrics
