"""V2 request contracts and immutable catalog pins."""

import json
import re
from collections import Counter, deque

from .platform_v2 import SPEC, validate_parameters
from .store import ROOT, Fault, dumps, safe_relative, sha

VERSION = "2.0.0"
SCHEMA = "2.0-workflow"
QC_ENGINE = "platform.asset_qc"
PRESETS = {
    "inspect_data": ["qc_report"],
    "graph_inspect": ["graph_report"],
    "build_network": ["network"],
    "refine_connectivity": ["refined_network"],
    "reduce_network": ["reduced_network", "mapping"],
    "parameterize": ["physical_model", "scenario"],
    "simulate": ["simulation_run"],
    "history_match": ["posterior_model", "validation"],
    "optimize": ["scenario_comparison"],
}
KINDS = ["real_index", "synthetic", "field"]
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
HASH = re.compile(r"[0-9a-f]{64}")
RESERVED_REASON = "该科学阶段的 V2 引擎适配已延期，当前版本仅保存工作流定义。"
CONFIG_KEYS = {
    "scope_id",
    "scope_sha256",
    "model_id",
    "model_version",
    "model_sha256",
    "coordinate_domain",
}
MAX_CSV = 4 * 1024**2


def require(condition, code, message, status=422):
    if not condition:
        raise Fault(status, code, message)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def hash_json(value):
    return sha(dumps(value).encode("utf-8"))


def engine(operation):
    if operation == "inspect_data":
        return QC_ENGINE
    return next(
        (f"reserved.{kind}" for kind, spec in SPEC.items() if spec[1] == operation),
        f"reserved.{operation}",
    )


def reserved_kind(stage):
    value = stage["engine_id"]
    if isinstance(value, str) and value.startswith("reserved."):
        kind = value.removeprefix("reserved.")
        if kind in SPEC and SPEC[kind][1] == stage["operation"]:
            return kind
    return None


def templates():
    result = []
    for operation, roles in PRESETS.items():
        runnable = operation == "inspect_data"
        stage = {
            "stage_id": operation,
            "operation": operation,
            "engine_id": engine(operation),
            "engine_version": VERSION,
            "data_kind": KINDS[0],
            "depends_on": [],
            "inputs": [],
            "config": {},
            "expected_roles": list(roles),
        }
        result.append(
            {
                **stage,
                "stage": stage,
                "runnable": runnable,
                "blocked_reason": None if runnable else RESERVED_REASON,
                "requires_source_asset": runnable,
                "data_kinds": list(KINDS),
                "engine_choices": [
                    stage["engine_id"],
                    *[
                        f"reserved.{key}"
                        for key, spec in SPEC.items()
                        if spec[1] == operation
                        and f"reserved.{key}" != stage["engine_id"]
                    ],
                ],
            }
        )
    return {"schema_version": SCHEMA, "templates": result, "items": result}


def object_fields(value, fields, code):
    require(
        isinstance(value, dict) and set(value) == set(fields.split()),
        code,
        "工作流对象字段缺失或含未支持字段",
    )


def ids(value, minimum, maximum, code):
    require(
        isinstance(value, list)
        and minimum <= len(value) <= maximum
        and all(matches(ID, x) for x in value)
        and len(set(value)) == len(value),
        code,
        "列表包含无效或重复标识，或超出数量限制",
    )


def catalog(store, project, object_id, category, data_kind):
    require(matches(ID, object_id), "REFERENCE", "目录标识无效")
    row = store.obj(object_id, category, project)
    require(
        row.get("data_kind") == data_kind, "DATA_KIND", "目录记录的数据域与阶段不一致"
    )
    return row


def asset_path(base, pin):
    """Resolve only the two source layouts owned by Store; reject symlink redirects."""
    if pin["storage"] == "workspace":
        root = base
        expected = f"blobs/{pin['project_id']}/{pin['sha256']}"
        require(pin["source_ref"] == expected, "ASSET_PATH", "资产不是本项目的登记文件")
    else:
        root = (ROOT / "handoff").resolve()
    try:
        path = safe_relative(root, pin["source_ref"])
        require(path == root / pin["source_ref"], "ASSET_PATH", "资产路径不能重定向")
        return path
    except (OSError, RuntimeError) as exc:
        raise Fault(422, "ASSET_PATH", "无法安全解析资产文件") from exc
    except Fault as exc:
        raise Fault(422, "ASSET_PATH", str(exc)) from exc


def source_pin(store, project, entry, kind, context):
    row = catalog(store, project, entry["asset_id"], "assets", kind)
    require(row.get("role") == entry["role"], "ROLE", "输入角色与登记资产角色不一致")
    require(
        entry["sha256"] == row.get("sha256"),
        "ASSET_HASH",
        "输入摘要与登记摘要不一致",
        409,
    )
    require(
        type(row.get("size_bytes")) is int
        and row["size_bytes"] > 0
        and isinstance(row.get("source_ref"), str),
        "ASSET",
        "资产登记缺少有效文件信息",
    )
    bindings, binding_context = {}, {}
    if row.get("model_id") is not None:
        model = catalog(store, project, row["model_id"], "models", kind)
        bindings["model"] = {"id": model["id"], "catalog_sha256": hash_json(model)}
        binding_context["model_id"] = model["id"]
        binding_context["scope_id"] = model.get("scope_id")
        binding_context["coordinate_domain"] = model.get("coordinate_domain")
        if row.get("scope_id") is not None:
            require(
                binding_context["scope_id"] == row["scope_id"],
                "SCOPE",
                "资产的模型不属于登记范围",
            )
    scope_id = row.get("scope_id", binding_context.get("scope_id"))
    if scope_id is not None:
        scope = catalog(store, project, scope_id, "scopes", kind)
        bindings["scope"] = {"id": scope["id"], "catalog_sha256": hash_json(scope)}
        binding_context["scope_id"] = scope["id"]
        scope_domain = scope.get("coordinate_domain")
        if scope_domain is not None:
            require(
                binding_context.get("coordinate_domain") in (None, scope_domain),
                "SCOPE",
                "资产的模型与范围坐标域不一致",
            )
            binding_context["coordinate_domain"] = scope_domain
    for key in ("scope_id", "model_id", "coordinate_domain"):
        if row.get(key) is not None:
            require(
                binding_context.get(key) in (None, row[key]),
                "SCOPE",
                f"登记资产的 {key} 与目录不一致",
            )
            binding_context[key] = row[key]
        if context.get(key) is not None and binding_context.get(key) is not None:
            require(
                binding_context[key] == context[key],
                "SCOPE",
                f"资产 {key} 与阶段不一致",
            )
    if row.get("storage") == "workspace":
        require(
            row.get("format") == "csv"
            and row.get("status") == "validated"
            and isinstance(row.get("unit"), str)
            and row["size_bytes"] <= MAX_CSV,
            "ASSET",
            "仅接受已校验的项目 CSV 资产",
        )
    elif row.get("storage") == "handoff":
        declared = json.loads(
            (ROOT / "handoff" / "SHA256_manifest.json").read_text(encoding="utf-8-sig")
        )
        require(
            declared.get(row["source_ref"]) == entry["sha256"]
            and row.get("status") == "verified"
            and row.get("format") in ("zip", "npz"),
            "ASSET",
            "交付资产与受信清单不一致",
        )
    else:
        raise Fault(422, "ASSET", "资产来源未登记")
    pin = {
        key: row.get(key)
        for key in (
            "project_id",
            "data_kind",
            "size_bytes",
            "format",
            "storage",
            "source_ref",
            "unit",
            "scope_id",
            "model_id",
            "coordinate_domain",
        )
    }
    pin.update(entry, **binding_context, bindings=bindings)
    pin["catalog_sha256"] = hash_json(row)
    asset_path(store.base, pin)
    return pin


def context_pins(store, project, stage):
    conf, kind = stage["config"], stage["data_kind"]
    schema_kind = reserved_kind(stage)
    param_keys = SPEC[schema_kind][3].keys() if schema_kind else set()
    require(
        isinstance(conf, dict) and conf.keys() <= CONFIG_KEYS | param_keys,
        "CONFIG",
        "配置只接受登记引用及引擎已声明的结构化参数",
    )
    if schema_kind:
        validate_parameters(
            schema_kind, {k: v for k, v in conf.items() if k in param_keys}
        )
    if any(key in conf for key in ("model_version", "model_sha256")):
        require("model_id" in conf, "MODEL", "模型版本和摘要需要 model_id")
    if "model_version" in conf:
        require(
            type(conf["model_version"]) is int and conf["model_version"] > 0,
            "MODEL",
            "模型版本必须为正整数",
        )
    model = (
        catalog(store, project, conf["model_id"], "models", kind)
        if "model_id" in conf
        else None
    )
    if "model_version" in conf:
        require(
            model.get("version") == conf["model_version"],
            "MODEL",
            "模型版本不一致",
            409,
        )
    if "scope_id" in conf and model is not None:
        require(
            model.get("scope_id") == conf["scope_id"], "SCOPE", "模型不属于指定范围"
        )
    scope_id = conf.get("scope_id", (model or {}).get("scope_id"))
    scope = (
        catalog(store, project, scope_id, "scopes", kind)
        if scope_id is not None or "scope_id" in conf
        else None
    )
    pins = {}
    for key, row in (("model", model), ("scope", scope)):
        expected = conf.get(f"{key}_sha256")
        if f"{key}_sha256" in conf:
            require(
                row is not None and matches(HASH, expected),
                "CONFIG",
                "记录摘要需要对应目录记录及有效 SHA-256",
            )
        if row is not None:
            digest = hash_json(row)
            require(
                expected is None or expected == digest,
                key.upper(),
                "目录记录摘要不一致",
                409,
            )
            pins[key] = {"id": row["id"], "catalog_sha256": digest}
            if key == "model":
                pins[key]["version"] = row.get("version")
    coordinates = [
        row["coordinate_domain"]
        for row in (scope, model)
        if row and row.get("coordinate_domain")
    ]
    if "coordinate_domain" in conf and (
        coordinates or "coordinate_domain" not in param_keys
    ):
        value = conf["coordinate_domain"]
        require(
            matches(ID, value) and coordinates and value == coordinates[0],
            "SCOPE",
            "坐标域必须与登记的模型或范围一致",
        )
    require(
        all(x == coordinates[0] for x in coordinates),
        "SCOPE",
        "范围和模型的坐标域不一致",
    )
    context = {f"{key}_id": value["id"] for key, value in pins.items()}
    if coordinates:
        context["coordinate_domain"] = coordinates[0]
    return pins, context


def validate(store, request):
    object_fields(
        request, "schema_version project_id workflow_id stages", "WORKFLOW_SCHEMA"
    )
    require(
        request["schema_version"] == SCHEMA, "WORKFLOW_SCHEMA", "不支持的工作流协议版本"
    )
    project = request["project_id"]
    workflow_id = request["workflow_id"]
    require(matches(ID, project), "PROJECT", "项目标识无效")
    require(
        matches(ID, workflow_id) and workflow_id != "templates",
        "WORKFLOW_ID",
        "工作流标识无效或为保留字",
    )
    store.project(project, write=True)
    stages = request["stages"]
    require(
        isinstance(stages, list) and 1 <= len(stages) <= 64,
        "STAGES",
        "工作流需要 1–64 个阶段",
    )
    by_id, snapshots, contexts = {}, {}, {}
    for stage in stages:
        object_fields(
            stage,
            "stage_id operation engine_id engine_version data_kind depends_on inputs config expected_roles",
            "STAGE_SCHEMA",
        )
        sid, op, kind = stage["stage_id"], stage["operation"], stage["data_kind"]
        require(matches(ID, sid) and sid not in by_id, "STAGE_ID", "阶段标识无效或重复")
        require(isinstance(op, str) and op in PRESETS, "OPERATION", "未知工作流操作")
        require(
            (stage["engine_id"] == engine(op) or reserved_kind(stage))
            and stage["engine_version"] == VERSION,
            "ENGINE",
            "引擎、操作或版本与 V2 工作流能力不符",
        )
        require(kind in KINDS, "DATA_KIND", "未知数据域")
        ids(stage["depends_on"], 0, 63, "DEPENDENCY")
        ids(stage["expected_roles"], 1, 64, "ROLE")
        if stage["engine_id"] == QC_ENGINE:
            require(
                stage["expected_roles"] == PRESETS[op],
                "ROLE",
                "资产质检仅产生 qc_report",
            )
        entries = stage["inputs"]
        require(
            isinstance(entries, list) and len(entries) <= 64,
            "INPUT",
            "每个阶段最多 64 个输入",
        )
        pins, contexts[sid] = context_pins(store, project, stage)
        sources, keys = [], set()
        for entry in entries:
            require(isinstance(entry, dict), "INPUT", "阶段输入必须是对象")
            direct = "asset_id" in entry
            object_fields(
                entry,
                "role asset_id sha256" if direct else "role from_stage output_role",
                "INPUT",
            )
            require(matches(ID, entry["role"]), "ROLE", "输入角色无效")
            if direct:
                require(
                    matches(HASH, entry["sha256"]),
                    "ASSET_HASH",
                    "预期摘要必须为小写 SHA-256",
                )
                pin = source_pin(store, project, entry, kind, contexts[sid])
                sources.append(pin)
                key = (entry["role"], entry["asset_id"])
            else:
                require(
                    matches(ID, entry["from_stage"])
                    and matches(ID, entry["output_role"]),
                    "INPUT",
                    "阶段输出引用无效",
                )
                key = (entry["role"], entry["from_stage"], entry["output_role"])
            require(key not in keys, "INPUT", "重复的阶段输入")
            keys.add(key)
        for name in ("scope_id", "model_id", "coordinate_domain"):
            known = {pin[name] for pin in sources if pin[name] is not None}
            require(len(known) <= 1, "SCOPE", f"登记资产的 {name} 互不兼容")
            if known:
                contexts[sid].setdefault(name, next(iter(known)))
        if stage["engine_id"] == QC_ENGINE:
            require(sources, "INPUT", "资产质检至少需要一个直接登记的来源资产")
        by_id[sid] = stage
        snapshots[sid] = {"stage": stage, "catalog": pins, "sources": sources}
    children = {sid: [] for sid in by_id}
    pending = Counter()
    for sid, stage in by_id.items():
        for parent in stage["depends_on"]:
            require(
                parent in by_id and parent != sid,
                "DEPENDENCY",
                "依赖须引用本工作流的另一阶段",
            )
            children[parent].append(sid)
            pending[sid] += 1
        for entry in stage["inputs"]:
            if "from_stage" not in entry:
                continue
            parent = entry["from_stage"]
            require(parent in stage["depends_on"], "DEPENDENCY", "输入须来自直接依赖")
            require(
                entry["output_role"] in by_id[parent]["expected_roles"],
                "ROLE",
                "上游未声明所需输出角色",
            )
            require(
                by_id[parent]["data_kind"] == stage["data_kind"],
                "DATA_KIND",
                "不可跨数据域传递输出",
            )
            for key, value in contexts[sid].items():
                require(
                    contexts[parent].get(key, value) == value,
                    "SCOPE",
                    "上游输出的模型或范围不兼容",
                )
    ready = deque(sid for sid in by_id if not pending[sid])
    order = []
    while ready:
        sid = ready.popleft()
        order.append(sid)
        for child in children[sid]:
            pending[child] -= 1
            if not pending[child]:
                ready.append(child)
    require(len(order) == len(stages), "DAG_CYCLE", "工作流不能包含依赖环")
    return order, snapshots


def verify_catalog_snapshot(store, project, snapshot):
    stage = snapshot["stage"]
    pins, context = context_pins(store, project, stage)
    current = [
        source_pin(store, project, entry, stage["data_kind"], context)
        for entry in stage["inputs"]
        if "asset_id" in entry
    ]
    require(
        pins == snapshot["catalog"] and current == snapshot["sources"],
        "SNAPSHOT_CHANGED",
        "目录记录与原始快照不同，须创建新工作流",
        409,
    )
