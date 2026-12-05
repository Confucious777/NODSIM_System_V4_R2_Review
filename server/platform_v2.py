"""V2 configuration records and algorithm registration contracts."""

import json
import math
from pathlib import Path
import re

from jsonschema import Draft202012Validator
from .store import Fault, ROOT, digest, dumps, label, now, sha, uid

SOFTWARE_VERSION = "2.0.0"
WORKFLOW_SCHEMA = json.loads(
    (ROOT / "handoff_v2/02_接口与配置/workflow_request.schema.json").read_text(
        encoding="utf-8-sig"
    )
)
DOMAINS = ("real_index", "synthetic", "field")


def number(*, minimum=None, maximum=None, positive=False):
    info = {"type": "number"}
    if minimum is not None:
        info["minimum"] = minimum
    if maximum is not None:
        info["maximum"] = maximum
    if positive:
        info["exclusiveMinimum"] = 0
    return info


def integer(minimum, maximum):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def array(items, minimum, maximum):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def choice(*values):
    return {"enum": list(values)}


# Required roles describe the future run. An incomplete configuration may be saved.
SPEC = {
    "registration": (
        "地震索引与配准",
        "inspect_data",
        ("registration",),
        {
            "reference_origin": array({"type": "integer"}, 3, 3),
            "reference_shape": array(integer(1, 20000), 3, 3),
            "coordinate_domain": choice("native_index", "physical"),
            "vertical_offset_samples": integer(-4000, 4000),
            "crs": {"type": "string", "maxLength": 128},
            "vertical_unit": choice("sample", "m", "ft"),
        },
    ),
    "static_model": (
        "静态建网",
        "build_network",
        ("seismic", "roi"),
        {
            "block_size": integer(1, 256),
            "connectivity": choice(6, 18, 26),
            "roi_bounds": array(array({"type": "integer"}, 2, 2), 3, 3),
            "fracture_threshold": number(),
            "fault_threshold": number(),
            "cave_threshold": number(),
            "vug_threshold": number(),
            "matrix_mask": {"type": "boolean"},
        },
    ),
    "connections": (
        "连接与完井",
        "refine_connectivity",
        ("interface_features", "trajectory", "completion"),
        {
            "edge_kinds": array(choice("flow", "exchange", "completion"), 1, 3),
            "max_path_cells": integer(1, 100000),
            "missing_completion": choice("report", "block"),
            "min_coverage": number(minimum=0, maximum=1),
        },
    ),
    "reduction": (
        "物理降阶",
        "reduce_network",
        ("fine_graph", "boundary_conditions", "parameter_provenance"),
        {
            "retained_fractions": array(number(positive=True, maximum=1), 1, 12),
            "repeats": integer(1, 100),
            "protect_wells": {"type": "boolean"},
            "preserve_ports": {"type": "boolean"},
            "max_relative_error": number(minimum=0, maximum=1),
            "target_dof": integer(1, 100000000),
        },
    ),
    "physics": (
        "物理参数",
        "parameterize",
        (
            "pore_volume",
            "transmissibility",
            "well_index",
            "pvt",
            "relperm",
            "initial_state",
        ),
        {
            "PV_scale": number(positive=True),
            "Tflow_scale": number(positive=True),
            "Tex_scale": number(positive=True),
            "WI_scale": number(positive=True),
            "pressure_unit": choice("MPa", "bar"),
            "volume_unit": choice("m3"),
            "time_unit": choice("d", "s"),
        },
    ),
    "simulation": (
        "三相正演",
        "simulate",
        ("pvt", "relperm", "initial_state", "schedule", "boundary_conditions"),
        {
            "start_day": number(minimum=0),
            "end_day": number(positive=True),
            "dt_initial_day": number(positive=True),
            "dt_min_day": number(positive=True),
            "dt_max_day": number(positive=True),
            "balance_tolerance": number(positive=True, maximum=1),
            "gravity": {"type": "boolean"},
            "crossflow": {"type": "boolean"},
            "volatile_oil": {"type": "boolean"},
            "immiscible_gas": {"type": "boolean"},
        },
    ),
    "assimilation": (
        "历史拟合",
        "history_match",
        ("observations", "schedule", "prior_bounds", "measurement_errors"),
        {
            "ensemble_size": integer(2, 10000),
            "seed": integer(0, 4294967295),
            "fit_window": array(number(minimum=0), 2, 2),
            "alpha": array(number(positive=True), 1, 100),
            "observation_error_scale": number(positive=True),
        },
    ),
    "scenario": (
        "开发方案",
        "simulate",
        ("schedule", "initial_state"),
        {
            "start_day": number(minimum=0),
            "end_day": number(positive=True),
            "rate_multiplier": number(positive=True),
            "bhp_limit": number(positive=True),
            "pressure_unit": choice("MPa", "bar"),
            "report_interval_day": number(positive=True),
        },
    ),
    "optimization": (
        "方案优化",
        "optimize",
        ("base_scenario", "constraints", "objective"),
        {
            "objective": choice(
                "oil_cumulative", "gas_cumulative", "water_injected", "npv"
            ),
            "max_evaluations": integer(1, 10000),
            "max_water_injection": number(minimum=0),
            "min_bhp": number(positive=True),
            "discount_rate": number(minimum=0, maximum=1),
            "seed": integer(0, 4294967295),
        },
    ),
    "ai_plugin": (
        "智能算法接口",
        "optimize",
        ("plugin_manifest",),
        {
            "family": choice(
                "deep_learning", "graph_neural_network", "reinforcement_learning"
            ),
            "plugin_id": {"type": "string", "pattern": r"^[a-zA-Z0-9._-]{1,120}$"},
            "contract": choice("v3-proposal"),
            "interface_version": {"type": "string", "maxLength": 40},
        },
    ),
}


def schema_for(kind, *, archived=False):
    properties = dict(SPEC[kind][3])
    if archived and kind == "assimilation":
        properties["holdout_window"] = array(number(minimum=0), 2, 2)
    return {"type": "object", "additionalProperties": False, "properties": properties}


def metadata(key):
    if key == "config-schema":
        return {
            "items": [
                {
                    "kind": k,
                    "label": title,
                    "required_roles": list(roles),
                    "parameter_schema": schema_for(k),
                }
                for k, (title, _op, roles, _fields) in SPEC.items()
            ]
        }
    if key == "capabilities":
        # The registry is separate from the V1 compatibility worker registry.
        rows = [
            {
                "engine_id": "platform.asset_qc",
                "version": SOFTWARE_VERSION,
                "operation": "inspect_data",
                "description": "登记资产摘要复核",
                "availability": "runnable_verified",
                "outputs": ["qc_report"],
                "supported_data_kinds": list(DOMAINS),
                "required_roles": [],
                "parameter_schema": {"type": "object", "additionalProperties": False},
                "scope": "software_qc",
            }
        ]
        for kind, (title, operation, roles, _) in SPEC.items():
            rows.append(
                {
                    "engine_id": "reserved." + kind,
                    "version": SOFTWARE_VERSION,
                    "operation": operation,
                    "description": title,
                    "reason": (
                        "V3 算法插件契约预留"
                        if kind == "ai_plugin"
                        else "算法适配待开发与验证"
                    ),
                    "availability": "reserved",
                    "supported_data_kinds": list(DOMAINS),
                    "required_roles": list(roles),
                    "parameter_schema": schema_for(kind),
                    "scope": "reserved_science",
                }
            )
        return {"items": rows}
    raise KeyError(key)


def validate_parameters(kind, params):
    err = next(Draft202012Validator(schema_for(kind, archived=True)).iter_errors(params), None)
    if err:
        raise Fault(422, "PARAMETERS", err.message)
    # JSON's parser can otherwise accept NaN and infinity.
    try:
        dumps(params)
    except ValueError as exc:
        raise Fault(422, "NONFINITE", "配置中应使用有限数值") from exc
    if kind == "assimilation":
        fit, archived_window = params.get("fit_window"), params.get("holdout_window")
        if any(window and window[0] > window[1] for window in (fit, archived_window)):
            raise Fault(422, "WINDOW", "历史截止时刻须晚于起算时刻")
        if fit and archived_window and fit[1] >= archived_window[0]:
            raise Fault(422, "WINDOW", "旧配置中的评价时段须与拟合时段独立")
        a = params.get("alpha")
        if a and not math.isclose(sum(1 / x for x in a), 1, rel_tol=1e-8):
            raise Fault(422, "ALPHA", "同化膨胀系数的倒数和应为 1")
    if (
        kind in ("simulation", "scenario")
        and "end_day" in params
        and params.get("start_day", 0) >= params["end_day"]
    ):
        raise Fault(422, "TIME", "结束时刻应晚于开始时刻")
    if kind == "simulation":
        steps = [
            params[k]
            for k in ("dt_min_day", "dt_initial_day", "dt_max_day")
            if k in params
        ]
        if steps != sorted(steps):
            raise Fault(422, "TIME_STEP", "最小、初始与最大时间步应依次增大")
    if kind == "static_model" and any(a > b for a, b in params.get("roi_bounds", [])):
        raise Fault(422, "ROI", "研究范围各轴起点应小于或等于终点")


def reference_inputs(store, project, inputs):
    if not isinstance(inputs, list) or len(inputs) > 100:
        raise Fault(422, "INPUTS", "每条配置最多绑定 100 个登记资产")
    indexed = []
    seen = set()
    for row in inputs:
        if (
            not isinstance(row, dict)
            or set(row) != {"asset_id", "role", "sha256"}
            or not all(isinstance(v, str) for v in row.values())
        ):
            raise Fault(422, "INPUT_PIN", "资产引用需包含 ID、用途和 SHA-256")
        a = store.obj(row["asset_id"], "assets", project)
        if row["role"] != a["role"] or row["sha256"] != a["sha256"]:
            raise Fault(409, "INPUT_PIN", "登记用途或摘要与引用不一致")
        p = store.asset_path(a)
        if not p.is_file() or digest(p) != a["sha256"]:
            raise Fault(409, "INPUT_TAMPER", "登记文件缺失或实际摘要改变")
        if a["id"] in seen:
            raise Fault(422, "INPUT_PIN", "同一资产仅需登记一次")
        seen.add(a["id"])
        indexed.append(
            {
                **row,
                "unit": a.get("unit"),
                "data_kind": a.get("data_kind"),
                "name": a["name"],
            }
        )
    return indexed


class V2Platform:
    def __init__(self, store):
        self.store = store
        with store.db() as c:
            c.executescript(
                (ROOT / "server/migrations/002_v2_configs.sql").read_text(
                    encoding="utf-8-sig"
                )
            )

    def list(self, project, kind=None):
        self.store.project(project)
        with self.store.db() as c:
            query = "SELECT payload FROM v2_configs WHERE project_id=?"
            values = [project]
            if kind is not None:
                query += " AND kind=?"
                values.append(kind)
            return [
                json.loads(row[0])
                for row in c.execute(query + " ORDER BY created_at DESC,id", values)
            ]

    def get(self, project, cid):
        self.store.project(project)
        with self.store.db() as c:
            row = c.execute(
                "SELECT payload FROM v2_configs WHERE project_id=? AND id=?",
                (project, cid),
            ).fetchone()
        if not row:
            raise Fault(404, "CONFIG", "该项目内没有这条配置记录")
        return json.loads(row[0])

    def create(self, project, payload):
        self.store.project(project, True)
        allowed = {
            "name",
            "kind",
            "model_id",
            "data_kind",
            "parameters",
            "inputs",
            "parent_id",
        }
        if set(payload) - allowed:
            raise Fault(422, "CONFIG_FIELDS", "配置包含未登记字段")
        name, kind = label(payload.get("name")), payload.get("kind")
        if kind not in SPEC:
            raise Fault(422, "CONFIG_KIND", "未登记的配置类型")
        params = payload.get("parameters", {})
        validate_parameters(kind, params)
        model_id = payload.get("model_id") or None
        model = self.store.obj(model_id, "models", project) if model_id else None
        domain = payload.get("data_kind") or (
            model["data_kind"] if model else "real_index"
        )
        if domain not in DOMAINS or model and domain != model["data_kind"]:
            raise Fault(409, "MODEL_DOMAIN", "该配置的数据域与模型版本不一致")
        pins = reference_inputs(self.store, project, payload.get("inputs", []))
        parent_id = payload.get("parent_id") or None
        parent = self.get(project, parent_id) if parent_id else None
        if parent and (parent["kind"], parent["data_kind"], parent["model_id"]) != (
            kind,
            domain,
            model_id,
        ):
            raise Fault(409, "CONFIG_LINEAGE", "父记录的配置类型、数据域或模型不匹配")
        required = set(SPEC[kind][2])
        available = {x["role"] for x in pins}
        blockers = [
            {
                "code": "ALGORITHM_PENDING",
                "reason": (
                    "V3 插件待验证" if kind == "ai_plugin" else "算法适配待开发与验证"
                ),
            }
        ]
        blockers += [
            {
                "code": "MISSING_ROLE",
                "reason": "待登记或核验资料",
                "required_input": role,
            }
            for role in sorted(required - available)
        ]
        if domain == "field" and model:
            blockers.extend(self.store.gate(model_id)["blockers"])
        pinned = {
            "kind": kind,
            "model_id": model_id,
            "data_kind": domain,
            "inputs": pins,
            "parameters": params,
        }
        record = {
            **pinned,
            "id": uid("config-v2"),
            "name": name,
            "project_id": project,
            "parent_id": parent_id,
            "revision": 1 + parent["revision"] if parent else 1,
            "created_at": now(),
            "schema_version": "2.0-config",
            "config_hash": sha(dumps(pinned).encode()),
            "gate": {"ready": False, "status": "blocked", "blockers": blockers},
        }
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if (
                c.execute(
                    "SELECT status FROM projects WHERE id=?", (project,)
                ).fetchone()[0]
                == "archived"
            ):
                raise Fault(409, "ARCHIVED", "归档项目为只读")
            c.execute(
                "INSERT INTO v2_configs VALUES(?,?,?,?,?,?)",
                (
                    record["id"],
                    project,
                    kind,
                    parent_id,
                    record["created_at"],
                    dumps(record),
                ),
            )
        return record

    def dispatch(self, method, path, query, body):
        if method == "GET" and path in ("/v2/capabilities", "/v2/config-schema"):
            return metadata(path.rsplit("/", 1)[1])
        match = re.fullmatch(r"/projects/([^/]+)/v2-configs(?:/([^/]+))?", path)
        if not match:
            return None
        project, cid = match.groups()
        if method == "GET":
            return (
                self.get(project, cid)
                if cid
                else {"items": self.list(project, query.get("kind"))}
            )
        if method == "POST" and not cid:
            return self.create(project, body)
        raise Fault(405, "METHOD", "配置版本仅开放读取和新增")
