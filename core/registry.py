"""Versioned dispatch and exact parameter/input specifications shared with the worker."""

from dataclasses import dataclass
from importlib.util import find_spec
import json
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "core/schemas"
ASSETS = json.loads((ROOT / "core/asset_catalog.json").read_text(encoding="utf-8"))
SEISMIC_CASES = json.loads((ROOT / "core/seismic_nodsim/host_cases.json").read_text(encoding="utf-8"))
ASSETS.update(SEISMIC_CASES["assets"])
GATE = json.loads((SCHEMAS / "field_gate.json").read_text(encoding="utf-8"))
ROIS = ["fault_track", "central", "cave_peak"]
ROI = {
    "roi": {"type": "string", "enum": ROIS, "default": "fault_track"},
    "block": {"type": "integer", "enum": [8, 16], "default": 16},
}
STATIC = {
    **ROI,
    "classification_mode": {"type": "string", "enum": ["fixed", "hysteresis"], "default": "fixed"},
    "f_high": {"type": "number", "enum": [0.005, 0.01, 0.025], "default": 0.01},
}
FLOW = {
    **ROI,
    "axis": {"type": "string", "enum": ["IL", "XL", "k"], "default": "k"},
    "mode": {"type": "string", "enum": ["steady", "transient"], "default": "steady"},
    "exchange_ratio": {"type": "number", "exclusiveMinimum": 0.0, "default": 0.1},
}
ASSIMILATION = {
    "seed": {"type": "integer", "minimum": 0, "maximum": 4294967295, "default": 815},
    "ensemble_size": {"type": "integer", "minimum": 2, "maximum": 64, "default": 24},
    "iterations": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
}

WELL_CONTROL = {
    "type": "object",
    "additionalProperties": False,
    "required": ["well", "control", "target"],
    "properties": {
        "well": {"enum": ["I", "P"]},
        "control": {
            "enum": [
                "shut",
                "produce_bhp",
                "produce_liquid_rate",
                "inject_water_rate",
                "inject_gas_rate",
                "inject_water_bhp",
                "inject_gas_bhp",
            ]
        },
        "target": {"type": "number", "minimum": 0},
        "bhp_limit": {"type": ["number", "null"], "exclusiveMinimum": 0},
    },
}
WELL_PARAMS = {
    "dt_days": {"type": "number", "minimum": 0.05, "maximum": 0.35, "default": 0.2},
    "events": {
        "type": "array",
        "minItems": 1,
        "maxItems": 32,
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["day", "wells"],
            "properties": {
                "day": {"type": "number", "minimum": 0, "exclusiveMaximum": 1.3},
                "wells": {"type": "array", "minItems": 1, "maxItems": 2, "items": WELL_CONTROL},
            },
        },
    },
}


@dataclass(frozen=True)
class Engine:
    operation: str
    engine_id: str
    kind: str
    roles: tuple
    sample: str
    params: dict
    outputs: tuple
    physics: tuple
    description: str
    availability: str = "runnable_verified"
    missing: tuple = ()
    memory_mb: int = 128
    version: str = __version__

    @property
    def parameter_schema(self):
        sample = {"type": "string", "const": self.sample, "default": self.sample}
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {"sample_id": sample, **self.params},
        }

    def checked_availability(self):
        if self.availability != "runnable_verified":
            return self.availability, self.description
        for role in self.roles:
            record = ASSETS[role]
            path = ROOT / record["path"]
            if not path.is_file() or path.stat().st_size != record["size_bytes"]:
                return "blocked_data", f"Missing or inconsistent immutable asset: {role}"
        deps = ["numpy", "scipy", "jsonschema", "threadpoolctl", "psutil"]
        if self.engine_id == "synthetic.threephase_wells":
            deps.append("pandas")
        if self.engine_id.startswith("seismic_nodsim."):
            deps += ["nodsim_core", "nodsim_handover", "yaml", "numba", "pandas", "openpyxl", "matplotlib", "plotly"]
        missing = [d for d in deps if find_spec(d) is None]
        if missing:
            return "blocked_data", "Missing runtime packages: " + ", ".join(missing)
        return self.availability, None

    def record(self):
        state, reason = self.checked_availability()
        pins = [{k: ASSETS[r][k] for k in ("asset_id", "role", "sha256")} for r in self.roles]
        return {
            "schema_version": "1.0",
            "operation": self.operation,
            "engine_id": self.engine_id,
            "version": self.version,
            "availability": state,
            "reason": reason,
            "description": self.description,
            "supported_data_kinds": [self.kind],
            "required_roles": list(self.roles),
            "inputs": pins,
            "sample_id": self.sample,
            "parameter_schema": self.parameter_schema,
            "field_gate_required": self.kind == "field" and self.sample not in ("tn_forward", "rc_plans"),
            "field_solver_ready": self.sample == "tn_forward",
            "required_evidence": list(self.missing),
            "supported_physics": list(self.physics),
            "supports_cancel": "process_only" if self.roles or self.sample in ("tn_forward", "rc_builder", "rc_plans") else False,
            "supports_checkpoint": False,
            "supports_progress": bool(self.roles) or self.sample in ("tn_forward", "rc_builder", "rc_plans"),
            "progress_semantics": "milestones; null between known phase completions",
            "outputs": list(self.outputs) + (["provenance"] if self.roles or self.sample in ("tn_forward", "rc_builder", "rc_plans") else []),
            "minimum_memory_mb": self.memory_mb,
        }


ENGINES = [
    Engine(
        "graph_inspect",
        "yingmai.full_graph",
        "real_index",
        ("legacy_v13_archive", "contact_update_archive"),
        "full_block16",
        {},
        ("topology_metrics", "topology_membership"),
        (),
        "Full VTP/NPZ topology, ROI voxel ownership and all eight two-sided face attributes.",
        memory_mb=224,
    ),
    Engine(
        "build_network",
        "yingmai.static24",
        "real_index",
        ("raw_roi24",),
        "roi24",
        {},
        ("labels", "nodes", "edges", "classification", "interface_features", "static_summary"),
        (),
        "Real horizontal 24×24 sample with fixed local 8×8 partition and index-only registration.",
    ),
    Engine(
        "build_network",
        "yingmai.static3d",
        "real_index",
        ("aligned_volumes", "volume_registration"),
        "aligned_rois",
        STATIC,
        ("labels", "nodes", "edges", "classification", "interface_features", "static_summary"),
        (),
        "Existing full static builder on a bounded aligned eight-attribute volume, global 8³/16³ blocks.",
    ),
    Engine(
        "simulate",
        "yingmai.roi_single_phase",
        "real_index",
        ("legacy_v13_archive",),
        "roi_networks",
        FLOW,
        ("roi_state", "balance", "roi_geometry"),
        ("dimensionless_single_phase",),
        "Existing matrix-free interior elimination on voxel faces. Recovered p*, q*, t* use ROI-local IDs.",
        memory_mb=224,
    ),
    Engine(
        "reduce_network",
        "yingmai.roi_schur",
        "real_index",
        ("legacy_v13_archive",),
        "roi_networks",
        FLOW,
        ("roi_state", "balance", "roi_geometry", "schur_comparison"),
        ("dimensionless_single_phase",),
        "Compare the same boundary conditions with independent fine-voxel CG and Schur elimination.",
        memory_mb=224,
    ),
    Engine(
        "simulate",
        "synthetic.threephase_wells",
        "synthetic",
        ("synthetic_case",),
        "well_schedule",
        WELL_PARAMS,
        ("well_series", "well_controls", "well_balance"),
        ("synthetic_threephase_black_oil",),
        "Four-node synthetic black oil, common datum, event-aligned pressure/rate switches and shut-ins.",
        memory_mb=160,
    ),
    Engine(
        "history_match",
        "synthetic.esmda",
        "synthetic",
        ("synthetic_case",),
        "pressure_drop",
        ASSIMILATION,
        ("history_series", "ensemble_parameters", "assimilation_metrics"),
        ("synthetic_threephase_black_oil", "es_mda"),
        "ES-MDA on log flow multiplier, synthetic pressure drop, first three time steps fit, last two held out.",
        memory_mb=128,
    ),
]


def disabled(operation, engine_id, kind, reason, missing, state="reserved"):
    return Engine(
        operation, engine_id, kind, (), "unavailable", {}, (), (), reason, state, tuple(missing), 0
    )


FIELD_GAPS = tuple(GATE["blocked"])
ENGINES += [
    disabled(
        "simulate",
        "field.forward",
        "field",
        "The delivered field physics gate is closed.",
        FIELD_GAPS,
        "blocked_data",
    ),
    disabled(
        "history_match",
        "field.history",
        "field",
        "Independent observations, controls and calibrated field model required.",
        FIELD_GAPS,
        "blocked_data",
    ),
    disabled(
        "build_network",
        "field.well_completion",
        "field",
        "Independent well trajectories, registration and completions required.",
        ("well_and_completion", "vertical_transform"),
        "blocked_data",
    ),
    disabled(
        "build_network",
        "field.matrix",
        "field",
        "Independent effective matrix mask required.",
        ("matrix_mask",),
        "blocked_data",
    ),
    disabled(
        "parameterize",
        "field.calibrate",
        "field",
        "Calibrated absolute PV/T/Tex/WI and independent engineering data required.",
        FIELD_GAPS,
        "blocked_data",
    ),
    disabled(
        "refine_connectivity",
        "field.refine_connectivity",
        "field",
        "Dynamic connectivity revision awaits evidence and a qualified adapter.",
        ("independent dynamic connectivity evidence",),
    ),
    disabled(
        "reduce_network",
        "field.fast_reduction",
        "field",
        "Production physical reduction awaits calibrated parameters and qualified operator.",
        ("calibrated physics", "validated physical coarse operator"),
    ),
    disabled(
        "simulate",
        "field.dynamic_allocation",
        "field",
        "Interwell allocation awaits time-resolved field states and signed phase flux.",
        ("measured wells", "qualified dynamic allocation engine"),
    ),
    disabled(
        "optimize",
        "field.optimize",
        "field",
        "Development optimization awaits a verified forecast model and operational constraints.",
        ("verified forecast", "optimization engine"),
    ),
    disabled(
        "build_network",
        "field.ai_model",
        "field",
        "No qualified AI model registered for the field sample.",
        ("validated AI model",),
    ),
]
for name, operation, kind, output, description in (
    ("load48", "graph_inspect", "real_index", ("network",), "英买名义井震几何 · 校验并加载冻结 48 节点网络"),
    ("builder48", "build_network", "real_index", ("network", "network_vtp", "source_mapping", "well_trajectory", "builder_status"), "从冻结的地震几何检查点重建英买 48 节点网络"),
    ("blackoil60", "simulate", "synthetic", ("solver_status", "solver_arrays", "run_status"), "英买几何与合成物性制度 · 60 天完整黑油正演"),
    ("history96", "history_match", "synthetic", ("solver_status", "solver_arrays", "run_status", "history_audit", "history_ensembles", "forecast_audit", "forecast_summary", "forecast_responses", "posterior_network", "posterior_arrays", "forecast_plan", "scientific_figures"), "英买几何与合成观测 · 72 天 ES-MDA 同化与 24 天留出预测"),
    ("predict96", "simulate", "synthetic", ("solver_status", "solver_arrays", "run_status", "posterior_network"), "重新加载基准后验网络与留出制度进行 96 天复算"),
):
    role_key = "network48" if name == "load48" else name
    if operation in ("simulate", "history_match"):
        output += ("solver_network", "solver_axes", "parameters_input", "schedule_input")
    if name == "history96":
        output += ("active_groups", "sensitivity_screen", "per_well_error", "observations_audit", "posterior_status", "forecast_ensemble_responses")
    ENGINES.append(Engine(operation, "seismic_nodsim." + name, kind,
        tuple(SEISMIC_CASES["roles"][role_key]), name, {}, output, (), description, memory_mb=1024, version="2.0.0"))

ENGINES.append(Engine("simulate", "seismic_nodsim.posterior96", "synthetic",
    (SEISMIC_CASES["roles"]["history96"][0],), "posterior96", {},
    ("solver_status", "solver_arrays", "run_status", "solver_network", "solver_axes", "parameters_input", "schedule_input"),
    (), "使用本轮拟合后验、基础物性和留出制度从初态回放", memory_mb=1024, version="2.0.0"))

_DYNAMIC = ("solver_status", "solver_arrays", "run_status", "solver_network", "solver_axes", "parameters_input", "schedule_input")
_S03 = (
    ("build", "build_network", "real_index", ("network", "network_vtp", "source_mapping", "well_trajectory"), ("candidate", "builder")),
    ("edit", "parameterize", "real_index", ("network", "network_vtp"), ("edits",)),
    ("forward", "simulate", "synthetic", _DYNAMIC, ("parameters", "schedule", "options")),
    ("history", "history_match", "synthetic", _DYNAMIC + ("posterior_network", "posterior_arrays", "posterior_state", "posterior_restart", "history_audit", "history_ensembles", "forecast_responses", "forecast_summary", "per_well_error", "active_groups", "observations_audit", "sensitivity_screen"), ("parameters", "schedule", "options", "observations", "groups", "fit")),
    ("future", "simulate", "synthetic", _DYNAMIC, ("schedule",)),
)
for name, operation, kind, output, fields in _S03:
    properties = {key: {"type": "array" if key in ("edits", "observations", "groups") else "object"} for key in fields}
    if name in ("forward", "history", "future"):
        properties["input_sources"] = {"type": "array", "maxItems": 60, "items": {"type": "object"}}
    if name in ("forward", "history"):
        properties["synthetic_pvt"] = {"type": "boolean"}
    if name == "build":
        properties["candidate"] = {"type": "string", "enum": ["carrier", "full", "near", "remote"]}
        properties["builder"] = {"type": "object", "additionalProperties": False, "properties": {
            key: {"type": "object" if key == "primary_role_counts" else "number"}
            for key in ("nominal_radius_m", "medium_interface_penalty", "remote_reservoir_limit", "vug_pool_limit", "primary_role_counts", "flow_states")}}
    pin_group = "builder48" if name == "build" else "network48"
    pins = tuple(SEISMIC_CASES["roles"][pin_group]) if name == "build" else ()
    ENGINES.append(Engine(operation, "seismic_nodsim.s03_" + name, kind, pins, "s03_"+name,
        properties, output, (), "用户配置 · " + name, memory_mb=1024, version="2.0.0"))

TN_FORWARD_ENGINE = "seismic_nodsim.tn_forward"
TN_FORWARD_FILES = {"network":"network.json", "engineering_parameters":"parameters_input.json",
                    "engineering_schedule":"schedule_input.json", "engineering_options":"solver_options.json"}
ENGINES.append(Engine("simulate", TN_FORWARD_ENGINE, "field", (), "tn_forward", {}, _DYNAMIC + ("history_restart",), (),
    "英买工程资料正演 · tNavigator 起算状态、物性和井控制度", memory_mb=1024, version="2.0.0"))

RC_BUILDER = "seismic_nodsim.rc_builder"
RC_PLANS = {"field": "seismic_nodsim.rc_plans_field", "synthetic": "seismic_nodsim.rc_plans_synthetic"}
RC_ENGINES = {RC_BUILDER, *RC_PLANS.values()}
ENGINES.append(Engine("build_network", RC_BUILDER, "real_index", (), "rc_builder",
    {"crs":{"type":"string","minLength":1,"maxLength":128},"z0_m":{"type":"number"},
     "dz_m":{"type":"number","exclusiveMinimum":0},"nodes":{"type":"integer","minimum":1,"maximum":256},
     "thresholds":{"type":"object"},"files":{"type":"object"}},
    ("network","network_vtp","source_mapping","well_trajectory","well_completion","grid","completion_trace",
     "cache_cavity","cache_vug","cache_fracture","cache_fault"), (),
    "新区块 SEG-Y 建模", memory_mb=1024,version="2.0.0"))
for kind, engine_id in RC_PLANS.items():
    ENGINES.append(Engine("simulate",engine_id,kind,(),"rc_plans",
        {"source_job_id":{"type":"string","pattern":"^job-[0-9a-f]{16}$"},"restart_ref":{"type":"string"},
         "restart_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"source_manifest_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},
         "scenario_ids":{"type":"array","minItems":1,"maxItems":8},"cutoff":{"type":"number"},
         "plans":{"type":"array","minItems":1,"maxItems":8},"method":{"enum":["batch","bayes"]},
         "objective":{"enum":["oil","oil_per_water","min_water_production"]},"constraints":{"type":"object"},
         "workers":{"type":"integer","minimum":1,"maximum":4},"evaluations":{"type":"integer","minimum":4,"maximum":32},
         "variables":{"type":"array","minItems":1,"maxItems":3,"items":{"type":"object",
          "required":["well","field","low","high"],"additionalProperties":False,"properties":{
          "well":{"type":"string"},"field":{"enum":["target","bhp_limit"]},"low":{"type":"number"},"high":{"type":"number"}}}}},
        ("comparison","scenario_arrays"),(),"开发方案批量预测与贝叶斯优化",memory_mb=1024,version="2.0.0"))

REGISTRY = {entry.engine_id: entry for entry in ENGINES}
