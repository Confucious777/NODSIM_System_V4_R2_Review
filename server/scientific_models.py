"""Bind S02 models to existing immutable artifacts and reviewed inputs."""

from core.io import read_json, sha256
from core.registry import ASSETS, ROOT, SEISMIC_CASES
from .store import Fault, dumps, now, safe_relative, sha, uid

KERNEL = ROOT / "core/seismic_nodsim"


def network_counts(net):
    return {
        "nodes": len(net["nodes"]), "wells": len(net["wells"]),
        "completions": len(net["completions"]),
        "flow": sum(edge["Tflow"] > 0 for edge in net["links"]),
        "exchange": sum(edge["Tex"] > 0 for edge in net["links"]),
    }


def input_config(store, conn, project, model_id, name, extra=None):
    case = "history96" if name in ("history96", "posterior96") else "blackoil60"
    pins = [{k: ASSETS[role][k] for k in ("role", "asset_id", "sha256")}
            for role in SEISMIC_CASES["roles"][case]]
    if name == "posterior96":
        # The published base parameters and forecast plan are part of the bound history case.
        pins = [pin for pin in pins if pin["role"] == SEISMIC_CASES["roles"]["history96"][0]]
    kind = "assimilation" if name == "history96" else "simulation"
    reviewed = {"kind": kind, "data_kind": "synthetic", "model_id": model_id, "inputs": pins,
                "parameters": {"sample_id": name, **(extra or {})}}
    config_id, created = uid("config-v2"), now()
    record = {**reviewed, "id": config_id, "project_id": project, "created_at": created,
              "schema_version": "2.0-config", "name": name + " · 已审核合成配置", "revision": 1,
              "parent_id": None, "config_hash": sha(dumps(reviewed).encode()),
              "gate": {"ready": True, "status": "ready", "blockers": [], "scope": "synthetic_only"}}
    conn.execute("INSERT INTO v2_configs VALUES(?,?,?,?,?,?)", (config_id, project, kind, None, created, dumps(record)))
    return config_id


def register(store, conn, job, req, folder, artifacts):
    name = req["engine_id"]
    if name not in ("seismic_nodsim.builder48", "seismic_nodsim.history96"):
        return
    builder = name.endswith("builder48")
    role = "network" if builder else "posterior_network"
    net = read_json(folder / artifacts[role]["relative_path"])
    project = job["project_id"]
    parent = store.obj(job["model_id"], "models", project)
    body = {"scope_id": parent.get("scope_id") or project + "-domain",
            "dataset": "seismic_nodsim", "coordinate_domain": "nominal_m", "data_kind": req["data_kind"],
            "parent_id": parent["id"], "version": parent["version"] + 1, "source_job_id": job["id"],
            "stage": "static_candidate" if builder else "synthetic_ready",
            "scientific_type": "seismic_static" if builder else "seismic_posterior",
            "artifact_manifest": f'/api/v1/jobs/{job["id"]}/manifest',
            "artifact_bindings": artifacts, "algorithm_version": req["engine_version"],
            "counts": network_counts(net), "coordinate_status": net["coordinate_status"],
            "parameter_status": net["parameter_status"], "units": net["units"]}
    if builder:
        static_id = store._obj(conn, project, "models", "Seismic-NODSIM · 48 节点 · " + job["id"][-6:], body)
        physics = {**body, "data_kind": "synthetic", "parent_id": static_id, "version": body["version"] + 1,
                   "stage": "synthetic_ready", "scientific_type": "seismic_forward", "sample_id": "blackoil60"}
        forward_id = store._obj(conn, project, "models", "S02 · 本轮 48 节点 · 60 天合成", physics)
        physics["configuration_id"] = input_config(store, conn, project, forward_id, "blackoil60", {"network_sha256": artifacts[role]["sha256"]})
        conn.execute("UPDATE objects SET body=? WHERE id=?", (dumps(physics), forward_id))
        d01_id = project + "-seismic-d01"
        if not conn.execute("SELECT 1 FROM objects WHERE id=?", (d01_id,)).fetchone():
            seed = KERNEL / "examples/history96/network.json"
            prior = read_json(seed)
            config_id = input_config(store, conn, project, d01_id, "history96", {"network_sha256": sha256(seed)})
            store._obj(conn, project, "models", "S02 · D01 合成先验 · 96 天", {
                "dataset": "seismic_nodsim", "data_kind": "synthetic", "stage": "synthetic_ready", "coordinate_domain": "nominal_m",
                "parent_id": project + "-synthetic", "scope_id": project + "-domain", "version": 2,
                "scientific_type": "seismic_prior", "sample_id": "history96", "algorithm_version": "2.0.0",
                "network_sha256": sha256(seed), "counts": network_counts(prior), "units": prior["units"],
                "coordinate_status": prior["coordinate_status"], "parameter_status": prior["parameter_status"],
                "configuration_id": config_id,
            }, d01_id)
    else:
        summary = read_json(folder / artifacts["forecast_summary"]["relative_path"])
        post = {**body, "sample_id": "posterior96", "history_end": summary["history_end"],
                "replay_mode": "from_initial_state", "upstream_configuration_id": parent.get("configuration_id")}
        posterior_id = store._obj(conn, project, "models", "S02 · 本轮 ES-MDA 后验 · " + job["id"][-6:], post)
        post["configuration_id"] = input_config(store, conn, project, posterior_id, "posterior96", {
            "source_job_id": job["id"], "history_end": summary["history_end"],
            "artifact_sha256": {r: artifacts[r]["sha256"] for r in ("posterior_network", "parameters_input", "forecast_plan")},
        })
        conn.execute("UPDATE objects SET body=? WHERE id=?", (dumps(post), posterior_id))


def binding(store, model, engine_id):
    if not model.get("scientific_type"):
        if engine_id == "seismic_nodsim.posterior96":
            raise Fault(409, "SCIENTIFIC_MODEL", "请选择本轮发布的历史拟合后验模型")
        return None
    if "seismic_nodsim." + str(model.get("sample_id")) != engine_id:
        raise Fault(409, "SCIENTIFIC_MODEL", "所选模型与已审核算例不匹配")
    if engine_id == "seismic_nodsim.history96":
        return None
    roles = ("network",) if engine_id.endswith("blackoil60") else ("posterior_network", "parameters_input", "forecast_plan")
    if any(role not in model.get("artifact_bindings", {}) for role in roles):
        raise Fault(409, "SCIENTIFIC_MODEL", "科学模型工件不完整")
    return {"source_job_id": model["source_job_id"],
            "roles": {role: model["artifact_bindings"][role]["sha256"] for role in roles}}


def reviewed_config(store, model):
    with store.db() as conn:
        row = conn.execute("SELECT payload FROM v2_configs WHERE id=? AND project_id=?",
                           (model["configuration_id"], model["project_id"])).fetchone()
    if row:
        import json
        config = json.loads(row[0])
        if config["model_id"] == model["id"] and config["parameters"].get("sample_id") == model["sample_id"]:
            return {"id": config["id"], "sha256": config["config_hash"]}
    # Preserve pre-S02-review checkpoints created before the V2 registry started binding reviewed cases.
    legacy = store.obj(model["configuration_id"], "configs", model["project_id"])
    if legacy.get("model_id") != model["id"] or legacy.get("sample_id") != model["sample_id"]:
        raise Fault(409, "SCIENTIFIC_CONFIG", "配置与科学模型不匹配")
    return {"id": legacy["id"], "sha256": legacy["sha256"]}


def artifact_path(store, model, role):
    if model.get("scientific_type") == "s04_field_prior":
        from .field_review import artifact_path as field_artifact_path

        return field_artifact_path(store, model, role)
    artifact = model.get("artifact_bindings", {}).get(role)
    if not artifact:
        raise Fault(409, "SCIENTIFIC_MODEL", "模型未登记此工件")
    source_job = artifact.get("source_job_id", model["source_job_id"])
    path = safe_relative(store.base / "runs" / source_job / "published", artifact["relative_path"])
    if not path.is_file() or sha256(path) != artifact["sha256"]:
        raise Fault(409, "SCIENTIFIC_MODEL", "模型工件 SHA-256 校验失败")
    return path


def load_model(store, model):
    kind = model.get("scientific_type")
    if kind == "seismic_prior":
        path = KERNEL / "examples/history96/network.json"
        if sha256(path) != model.get("network_sha256"):
            raise Fault(409, "SCIENTIFIC_MODEL", "先验网络 SHA-256 校验失败")
    elif kind:
        path = artifact_path(store, model, "posterior_network" if kind in ("seismic_posterior", "s03_posterior") else "network")
    else:
        raise Fault(409, "SCIENTIFIC_MODEL", "请选已登记的 Seismic-NODSIM 模型")
    return read_json(path)
