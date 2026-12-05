"""Read the archived patch contacts underlying a frozen engineering connection."""

import hashlib
import io
import math

import numpy as np

from core.registry import ASSETS

from . import scientific_models
from .store import ROOT, Fault, safe_relative


GEOMETRY_ROLE = "seismic_examples_yingmai_builder_inputs_geometric_support_npz"
SOURCE_ROLES = {1: "C", 2: "F", 3: "Mv"}


def connection_trace(store, model, net, query):
    if model.get("scientific_type") != "s04_field_prior":
        raise Fault(404, "CONNECTION_SOURCE", "该版本未登记工程连接源界面")
    identifier = query.get("id")
    link = next((edge for edge in net["links"] for kind, field in (("flow", "Tflow"), ("exchange", "Tex"))
                 if edge[field] > 0 and identifier == f'{kind}:{edge["a"]}:{edge["b"]}'), None)
    if link is None:
        raise Fault(404, "CONNECTION_SOURCE", "该连接未登记工程源界面")
    try:
        offset, limit = int(query.get("offset", 0)), int(query.get("limit", 25))
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError()
    except (ValueError, TypeError) as error:
        raise Fault(422, "CONNECTION_SOURCE", "请使用非负偏移量，每页 1 至 100 条") from error

    asset = ASSETS[GEOMETRY_ROLE]
    path = safe_relative(ROOT, asset["path"])
    if not path.is_file():
        raise Fault(404, "CONNECTION_SOURCE", "当前安装目录缺少已登记的源几何档案")
    source = path.read_bytes()
    if len(source) != asset["size_bytes"] or hashlib.sha256(source).hexdigest() != asset["sha256"]:
        raise Fault(409, "CONNECTION_SOURCE", "源几何与登记摘要不一致")
    with np.load(io.BytesIO(source), allow_pickle=False) as archive:
        pairs = archive["pairs"]
        areas = archive["face_area"]
        roles = archive["role"]
        centers = archive["xyz"]
    mapping = scientific_models.artifact_path(store, model, "source_mapping")
    with np.load(mapping, allow_pickle=False) as arrays:
        owners = arrays["owner"]
        patches = arrays["geometry_patch"]
    if len(owners) != len(roles) or not np.array_equal(patches, np.arange(len(roles))):
        raise Fault(409, "CONNECTION_SOURCE", "源几何与版本归属轴不一致")

    source_owner, target_owner = owners[pairs].T
    a, b = link["a"], link["b"]
    indices = np.flatnonzero(((source_owner == a) & (target_owner == b)) |
                             ((source_owner == b) & (target_owner == a)))
    exchange_mask = (roles[pairs[indices]] == 3).any(axis=1)
    supported = {"flow": float(areas[indices][~exchange_mask].sum()),
                 "exchange": float(areas[indices][exchange_mask].sum())}
    if (len(indices) != link["source_interfaces"] or any(
            not math.isclose(supported[kind], link[f"source_{kind}_area_m2"], rel_tol=1e-10, abs_tol=1e-7)
            for kind in supported)):
        raise Fault(409, "CONNECTION_SOURCE", "源界面计数或面积与冻结连接不一致")

    items = []
    for index in indices[offset:offset + limit]:
        endpoints = pairs[index] if source_owner[index] == a else pairs[index][::-1]
        items.append({
            "source_index": int(index), "patches": endpoints.tolist(),
            "roles": [SOURCE_ROLES[int(roles[patch])] for patch in endpoints],
            "centers_m": centers[endpoints].tolist(), "area_m2": float(areas[index]),
            "source_kind": "exchange" if (roles[endpoints] == 3).any() else "flow",
        })
    return {
        "model_id": model["id"], "edge_id": identifier, "nodes": [a, b],
        "total": len(indices), "offset": offset, "limit": limit, "items": items,
        "source_area_m2": supported, "coordinate_status": net["coordinate_status"],
        "coordinate_domain": "nominal_m", "evidence_type": "archived_patch_contacts",
        "source": {"asset_id": asset["asset_id"], "filename": path.name, "sha256": asset["sha256"]},
        "mapping_sha256": model["artifact_bindings"]["source_mapping"]["sha256"],
    }
