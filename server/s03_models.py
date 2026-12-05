"""Persist S03 model lineage with the existing object and artifact registry."""

from core.io import read_json
from .scientific_models import network_counts
from .store import Fault, digest

REQUIRED = {
    "build": {"builder", "candidate"}, "edit": {"edits"},
    "forward": {"parameters", "schedule"},
    "history": {"parameters", "schedule", "groups", "observations", "fit"},
    "future": {"schedule"},
}


def job_binding(store, model, engine):
    case = engine.split("s03_")[1]
    if model["data_kind"] == "field" or model.get("scientific_type") == "s04_field_prior":
        operation = "history_match" if case == "history" else "simulate"
        gate = store.gate(model["id"], operation)
        raise Fault(409, "FIELD_GATE", "现场物理先验须使用经过资料校验的现场任务", gate["blockers"])
    if case == "build":
        if model["id"] != model["project_id"] + "-static" or model.get("scope_id") != model["project_id"] + "-domain":
            raise Fault(409, "BUILDER_SOURCE", "请选择绑定已审计井震来源的英买原生研究域")
        return None
    if not model.get("scientific_type") or not model.get("source_job_id"):
        raise Fault(409, "SCIENTIFIC_MODEL", "请选择已发布的科学网络")
    if case == "future" and model.get("scientific_type") != "s03_posterior":
        raise Fault(409, "POSTERIOR_MODEL", "请选择有历史截止状态的本轮后验模型")
    artifacts = model.get("artifact_bindings", {})
    network_role = "posterior_network" if "posterior_network" in artifacts else "network"
    roles = [network_role]
    if case == "future":
        roles += ["parameters_input", "schedule_input", "solver_axes", "posterior_state"]
        if "posterior_restart" in artifacts:
            roles.append("posterior_restart")
    if any(role not in artifacts for role in roles):
        raise Fault(409, "SCIENTIFIC_MODEL", "输入模型工件不完整")
    return {"source_job_id": model["source_job_id"], "roles": {role: artifacts[role]["sha256"] for role in roles}}


def validate_user_config(model, engine, config):
    case = engine.split("s03_")[1]
    if not REQUIRED[case] <= config.keys():
        raise Fault(422, "S03_CONFIGURATION", "缺少任务配置字段", sorted(REQUIRED[case] - config.keys()))
    if case in ("history", "forward"):
        if not isinstance(config["parameters"], dict) or not {"physics", "initial"} <= config["parameters"].keys():
            raise Fault(422, "S03_CONFIGURATION", "必须明确配置物性和初始状态")
        physics = config["parameters"]["physics"]
        if not isinstance(physics, dict) or ("pvt_tables" not in physics and config.get("synthetic_pvt") is not True):
            raise Fault(422, "PVT_REQUIRED", "请提供完整 PVT 表，或明确选用核心合成 PVT 关系")
    if "schedule" in config and (not isinstance(config["schedule"], dict) or not {"events", "end_day"} <= config["schedule"].keys()):
        raise Fault(422, "S03_CONFIGURATION", "必须明确配置注采事件和结束日")
    if case == "history" and (not isinstance(config["fit"], dict) or not {"members", "workers", "iterations", "seed"} <= config["fit"].keys()):
        raise Fault(422, "S03_CONFIGURATION", "缺少 ES-MDA 集合设置")


def verify_input_sources(store, project, sources):
    if not isinstance(sources, list) or len(sources) > 60:
        raise Fault(422, "S03_SOURCE", "数据来源数量无效")
    result = []
    for ref in sources:
        if not isinstance(ref, dict) or set(ref) - {"id", "name", "sha256", "purpose"}:
            raise Fault(422, "S03_SOURCE", "数据来源字段无效")
        if ref.get("id"):
            asset = store.obj(ref["id"], "assets", project)
            if asset.get("status") != "validated" or ref.get("sha256") != asset.get("sha256") or digest(store.asset_path(asset)) != asset["sha256"]:
                raise Fault(409, "S03_SOURCE", "项目资产已经变化或尚未验证")
            result.append({"id": asset["id"], "name": asset["name"], "sha256": asset["sha256"], "purpose": ref.get("purpose")})
        else:
            result.append({"name": str(ref.get("name", ""))[:255], "purpose": ref.get("purpose")})
    return result


def register(store, conn, job, req, folder, artifacts):
    case = req["engine_id"].split("s03_")[1]
    if case not in ("build", "edit", "history"):
        return
    parent = store.obj(job["model_id"], "models", job["project_id"])
    role = "posterior_network" if case == "history" else "network"
    network = read_json(folder / artifacts[role]["relative_path"])
    kind = "synthetic" if case == "history" else "real_index"
    body = {"scope_id": parent.get("scope_id"), "dataset": parent["dataset"] if parent.get("dataset")=="project_segy" else "seismic_nodsim", "coordinate_domain": "nominal_m",
            "data_kind": kind, "parent_id": parent["id"], "version": parent["version"] + 1,
            "stage": "synthetic_ready" if case == "history" else "static_candidate",
            "scientific_type": {"build":"s03_network", "edit":"s03_edited", "history":"s03_posterior"}[case],
            "source_job_id": job["id"], "artifact_manifest": f'/api/v1/jobs/{job["id"]}/manifest',
            "artifact_bindings": artifacts, "algorithm_version": req["engine_version"],
            "counts": network_counts(network), "coordinate_status": network["coordinate_status"],
            "parameter_status": network["parameter_status"], "units": network["units"],
            "configuration_id": req["reviewed_config"]["id"], "configuration_sha256": req["reviewed_config"]["sha256"]}
    if case in ("edit", "history"):
        inherited = ["source_mapping", "well_trajectory"]
        if parent.get("dataset") == "project_segy":
            inherited += ["well_completion", "grid", "completion_trace", "cache_cavity", "cache_vug", "cache_fracture", "cache_fault"]
        for name in inherited:
            source = parent.get("artifact_bindings", {}).get(name)
            if source:
                body["artifact_bindings"][name] = {"source_job_id": parent["source_job_id"], **source}
    if case == "history":
        body.update(history_end=req["config"]["schedule"]["end_day"], replay_mode="checkpoint_restart" if "posterior_restart" in artifacts else "continuous_history_and_future",
                    posterior_representation="log_ensemble_mean")
    title = {"build": "S03 · 用户配置网络", "edit": "S03 · 物理参数子版本", "history": "S03 · 全历史后验"}[case]
    store._obj(conn, job["project_id"], "models", title + " · " + job["id"][-6:], body)
