"""Read an operator-registered, digest-pinned engineering preparation model."""

import os
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path

from core.io import read_json, sha256
from core.registry import TN_FORWARD_FILES
from nodsim_core.network import load
from nodsim_integration.field_preparation import readiness
from .scientific_models import network_counts
from .store import Fault, safe_relative

APPROVED_FILES = {
    "network": "network.json", "vtp": "network.vtp", "source_mapping": "source_mapping.npz",
    "well_trajectory": "well_trajectory.csv", "review": "field_preparation.json",
    "inventory": "source_inventory.csv", "completion_trace": "completion_trace.csv",
    "well_registration": "well_registration.csv", "physical_properties": "field_constitutive_candidate.json",
    "pvt": "pvt_engineering_normalized.csv", "relperm": "relperm_engineering_normalized.csv",
    "equilibrium": "equilibrium_engineering.csv", "controls": "history_control_candidates.csv",
    "control_conflicts": "history_conflict_rows.csv", "independent_observations": "independent_field_observations.csv",
}


OPTIONAL_FILES = {
    **{role: name for role, name in TN_FORWARD_FILES.items() if role != "network"},
    "engineering_initial_state": "engineering_initial_state.csv",
    "engineering_control_trace": "engineering_well_controls.csv",
    "tn_node_initial": "node_initial_state.csv",
    "tn_initial_audit": "mapping_review.json",
    "tn_completion_comparison": "completion_comparison.csv",
    "tn_component_coverage": "component_coverage.csv",
    "tn_vertical_sensitivity": "nominal_vertical_sensitivity.csv",
}


def register(store, project, source):
    store.project(project, True)
    source = Path(source).resolve()
    document = read_json(source / "field_preparation.json")
    if document.get("stage") != "engineering_prior" or document.get("data_kind") != "real_index":
        raise ValueError("输入须为已生成的现场物理先验资料")
    for name, pin in document["provenance"].items():
        if sha256(safe_relative(source, name)) != pin:
            raise ValueError(f"源资料 SHA-256 不匹配 {name}")
    network = load(source / "network.json")
    identity = sha256(source / "field_preparation.json")
    root = store.base / "field-review"
    root.mkdir(exist_ok=True)
    target = root / identity
    bindings = {}
    optional = {role:name for role,name in OPTIONAL_FILES.items() if name in document["provenance"]}
    for role, name in {**APPROVED_FILES, **optional}.items():
        path = source / name
        bindings[role] = {"relative_path": name, "sha256": sha256(path), "size_bytes": path.stat().st_size}
    if not target.is_dir():
        with TemporaryDirectory(prefix="stage-", dir=root) as temporary:
            stage = Path(temporary) / "files"
            stage.mkdir()
            for record in bindings.values():
                name = record["relative_path"]
                shutil.copyfile(source / name, stage / name)
                if sha256(stage / name) != record["sha256"]:
                    raise ValueError(f"复制核验失败 {name}")
            os.replace(stage, target)
    for record in bindings.values():
        if sha256(target / record["relative_path"]) != record["sha256"]:
            raise ValueError("同一先验版本存在不同文件摘要")
    model_id = f"{project}-s04-prior-{identity[:12]}"
    previous = [m for m in store.list_objects(project, "models") if m["id"] != model_id and
                m.get("scientific_type") == "s04_field_prior" and "tn_initial_audit" not in m.get("artifact_bindings", {})]
    parent = previous[0] if optional and len(previous) == 1 else store.obj(project + "-static", "models", project)
    engineering = document.get("engineering_forward")
    if engineering:
        parent_pins = [m for m in store.list_objects(project, "models")
                       if m.get("field_review_key") == engineering["source_revision"]]
        if len(parent_pins) != 1:
            raise ValueError("该工程正演版本须关联同一项目的 TN 起算版本")
        parent = parent_pins[0]
    title = ("S04-AB · 英买 30 天工程正演" if engineering else
             "S04-AB · 英买 TN 起算态映射" if optional else "S04-AB · 英买物理先验 · 已登记")
    if engineering and engineering.get("pvt_envelope"):
        title = "S04-Final · 英买全历史工程正演"
    elif engineering and engineering.get("inventory_constraint"):
        title += " · 库存约束版"
    body = {"data_kind":"real_index", "stage":"engineering_prior", "scientific_type":"s04_field_prior",
            "dataset":"seismic_nodsim", "coordinate_domain":"nominal_m", "coordinate_status": network["coordinate_status"],
            "parameter_status":"engineering_prior_unverified", "algorithm_version":"2.0.0", "parent_id": parent["id"],
            "version":parent["version"]+1, "scope_id": parent["scope_id"], "units":network["units"],
            "field_review_key":identity, "artifact_bindings":bindings, "counts":network_counts(network)}
    if engineering:
        body["engineering_forward"] = engineering
        body["parameter_status"] = "tn_engineering_prior"
    with store.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM objects WHERE id=?", (model_id,)).fetchone():
            store._obj(conn, project, "models", title, body, model_id)
    return store.obj(model_id, "models", project)


def artifact_path(store, model, role):
    allowed = {**APPROVED_FILES, **OPTIONAL_FILES}
    if model.get("scientific_type") != "s04_field_prior" or role not in allowed:
        raise Fault(404, "FIELD_REVIEW", "此模型没有登记该资料")
    binding = model.get("artifact_bindings", {}).get(role)
    if not binding or binding["relative_path"] != allowed[role]:
        raise Fault(404, "FIELD_REVIEW", "缺少可核验资料绑定")
    path = safe_relative(store.base / "field-review", model["field_review_key"] + "/" + binding["relative_path"])
    if not path.is_file() or path.stat().st_size != binding["size_bytes"] or sha256(path) != binding["sha256"]:
        raise Fault(409, "FIELD_REVIEW", "资料摘要校验失败")
    return path


def engineering_binding(store, model):
    if not model.get("engineering_forward"):
        raise Fault(409, "MODEL_BINDING", "请选择已登记的英买工程正演版本")
    roles = {role: sha256(artifact_path(store, model, role)) for role in TN_FORWARD_FILES}
    return {"field_review_key": model["field_review_key"], "roles": roles}


def gate(store, model, operation):
    document = read_json(artifact_path(store, model, "review"))
    evidence = document["field_evidence"]
    active = readiness(evidence, operation)
    forward, history = (readiness(evidence, name) for name in ("simulate", "history_match"))
    engineering = document.get("engineering_forward")
    if engineering:
        forward = {"ready": True, "blockers": []}
        if operation == "simulate":
            active = forward
    return {"model_id":model["id"], "data_kind":model["data_kind"], "stage":model["stage"],
            "ready":active["ready"], "field_ready":forward["ready"], "history_ready":history["ready"],
            "synthetic_ready":False, "operation":operation, "blockers":active["blockers"], "field_evidence":evidence,
            "nominal_metrics":document["metrics"], "tn_initial_projection":document.get("tn_initial_projection"),
            "engineering_forward":engineering}
