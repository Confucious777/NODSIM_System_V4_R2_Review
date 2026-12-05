"""Local versioned job entry point. All scientific dispatch is fixed at import time."""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from . import __version__
from .io import JobIssue, Output, read_json, resolve_inputs, sha256, text_json
from .registry import ENGINES, FIELD_GAPS, GATE, REGISTRY, ROOT, SCHEMAS, TN_FORWARD_ENGINE, RC_ENGINES, RC_BUILDER, RC_PLANS


class Events:
    def __init__(self):
        self.seq = 0

    def __call__(self, phase, message, *, progress=None, metrics=None, kind="phase"):
        self.seq += 1
        event = {
            "seq": self.seq,
            "time": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            "phase": phase,
            "progress": progress,
            "message": message,
            "metrics": metrics or {},
        }
        print(json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def validate(data, schema):
    from jsonschema import Draft202012Validator

    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error is not None:
        raise JobIssue("INVALID_REQUEST", f"{error.json_path}: {error.message}", 2)


def check_request(req):
    engine = REGISTRY.get(req["engine_id"])
    if req["data_kind"] == "field" and req["engine_id"] not in {TN_FORWARD_ENGINE, RC_PLANS["field"]}:
        reason = "The independent field-data gate is closed."
        missing = list(FIELD_GAPS)
        if engine and engine.kind == "field" and engine.operation == req["operation"]:
            reason = engine.description
            missing = list(dict.fromkeys((*engine.missing, *FIELD_GAPS)))
        raise JobIssue("FIELD_NOT_READY", reason, 3, missing)
    if engine is None or engine.operation != req["operation"] or req["engine_version"] != engine.version:
        raise JobIssue(
            "ENGINE_NOT_REGISTERED",
            "No registered adapter for the requested operation, engine and version.",
            3,
        )
    if engine.kind != req["data_kind"] or req.get("gate_manifest_asset_id"):
        raise JobIssue(
            "DOMAIN_MISMATCH", "The requested data kind or field gate conflicts with this sample.", 3
        )
    model = req.get("model_version_id")
    opposite = "static" if engine.kind == "synthetic" else "synthetic"
    if model in {f"yingmai-{opposite}", f'{req["project_id"]}-{opposite}'}:
        raise JobIssue(
            "MODEL_DOMAIN_MISMATCH", "The named baseline model belongs to the opposite data domain.", 3
        )
    state, reason = engine.checked_availability()
    if state != "runnable_verified":
        raise JobIssue("ENGINE_UNAVAILABLE", reason, 3, engine.missing or engine.roles)
    schema = engine.parameter_schema
    validate(req["config"], schema)
    params = {name: spec["default"] for name, spec in schema["properties"].items() if "default" in spec}
    params.update(req["config"])
    limit = req.get("resource_limits", {}).get("memory_mb")
    if limit is not None and limit < engine.memory_mb:
        raise JobIssue(
            "RESOURCE_LIMIT",
            f"{engine.engine_id} requires a memory budget of at least {engine.memory_mb} MiB.",
            3,
        )
    return engine, params


def dispatch(engine, config, assets, out, emit, bound=None):
    if engine.engine_id == RC_BUILDER:
        from nodsim_builder.project_input import build_case
        return build_case(bound, config, out, emit)
    if engine.engine_id in RC_PLANS.values():
        from .rc_forecast import run_plans
        return run_plans(bound, config, out, emit)
    if engine.engine_id == TN_FORWARD_ENGINE:
        from .s03 import engineering_forward

        return engineering_forward(bound, out, emit)
    if engine.engine_id.startswith("seismic_nodsim.s03_"):
        from .s03 import run

        return run(engine.sample.removeprefix("s03_"), config, bound, out, emit)
    if engine.engine_id.startswith("seismic_nodsim."):
        from .seismic_adapter import run_case

        return run_case(engine.sample, out, emit, bound=bound)
    from . import graph, static, flow, synthetic

    handlers = {
        "yingmai.full_graph": graph.inspect_graph,
        "yingmai.static24": static.build_24,
        "yingmai.static3d": static.build_3d,
        "yingmai.roi_single_phase": flow.run_roi,
        "yingmai.roi_schur": flow.compare_schur,
        "synthetic.threephase_wells": synthetic.run_wells,
        "synthetic.esmda": synthetic.run_esmda,
    }
    return handlers[engine.engine_id](config, assets, out, emit)


def process(req, stage, events):
    manifest = {
        "schema_version": "1.0",
        "job_id": req["job_id"],
        "operation": req["operation"],
        "engine_version": req["engine_version"],
        "data_kind": req["data_kind"],
        "status": "failed",
        "model_version_id": req.get("model_version_id"),
        "model_stage": "not_applicable",
        "metrics": {},
        "artifacts": [],
        "blockers": [],
        "error": None,
    }
    result_schema = read_json(SCHEMAS / "result_manifest.schema.json")
    published = []
    start = time.perf_counter()
    exit_code = 0
    try:
        if not __debug__:
            raise JobIssue(
                "CHECKS_DISABLED", "Source-kernel verification requires normal Python mode.", 3
            )
        engine, config = check_request(req)
        assets, pins = resolve_inputs(engine, req["inputs"])
        events("inputs_verified", "Validated the request and checked the scientific input digests.")
        from threadpoolctl import threadpool_limits
        import psutil
        import numpy, scipy.linalg  # Load both BLAS runtimes before limiting them.

        with (
            tempfile.TemporaryDirectory(dir=stage, prefix=".computing-") as name,
            threadpool_limits(limits=1),
        ):
            out = Output(Path(name), req["data_kind"])
            from .seismic_adapter import resolve_published_inputs

            if engine.engine_id in RC_ENGINES:
                from .rc_inputs import bound_inputs
                bound = bound_inputs(stage.parent.parent.parent, req)
            else:
                bound = resolve_published_inputs(req, stage)
            metrics = dispatch(engine, config, assets, out, events, bound)
            if not metrics or not out.artifacts:
                raise RuntimeError("Empty result from a registered engine")
            peak = psutil.Process().memory_info()
            peak_bytes = getattr(peak, "peak_wset", None)
            if peak_bytes is None and sys.platform.startswith("linux"):
                import resource

                peak_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
            metrics.update(
                elapsed_s=time.perf_counter() - start,
                peak_rss_mib=peak_bytes / (1 << 20) if peak_bytes else None,
                effective_blas_threads=1,
                field_solver_ready=engine.engine_id == TN_FORWARD_ENGINE,
            )
            limit = req.get("resource_limits", {}).get("memory_mb")
            if limit is not None and peak_bytes is not None and peak_bytes > limit * (1 << 20):
                raise JobIssue("MEMORY_BUDGET_EXCEEDED", f"Measured peak exceeded {limit} MiB.", 1)
            provenance = {
                k: req.get(k)
                for k in (
                    "schema_version",
                    "job_id",
                    "project_id",
                    "model_version_id",
                    "scenario_id",
                    "engine_id",
                    "engine_version",
                    "operation",
                    "data_kind",
                    "resource_limits",
                )
            }
            provenance.update(
                inputs=pins,
                config=config,
                scientific_binding=req.get("scientific_binding"),
                reviewed_config=req.get("reviewed_config"),
                inputs_mode="declared" if req["inputs"] else "builtin",
                request_sha256=hashlib.sha256(
                    json.dumps(req, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                ).hexdigest(),
                model_stage={"synthetic":"synthetic_ready", "field":"physical_ready"}.get(engine.kind, "index_only"),
                field_gate=GATE,
                source_manifest_sha256=sha256(ROOT / "core/engines/SOURCES.json"),
                python=sys.version.split()[0],
                packages={
                    p: version(p) for p in ("numpy", "scipy", "jsonschema", "threadpoolctl", "psutil")
                },
            )
            out.json("provenance", "provenance.json", provenance)
            if {r["role"] for r in out.artifacts} != set(engine.outputs) | {"provenance"}:
                raise RuntimeError("Output roles disagree with the engine contract")
            manifest.update(
                status="succeeded",
                model_stage=provenance["model_stage"],
                artifacts=out.artifacts,
                metrics=metrics,
            )
            validate(manifest, result_schema)
            for record in out.artifacts:
                path = stage / record["relative_path"]
                (out.directory / path.name).replace(path)
                published.append(path)
    except Exception as exc:
        for path in published:
            path.unlink(missing_ok=True)
        issue = (
            exc
            if isinstance(exc, JobIssue)
            else JobIssue("ENGINE_FAILED", f"{type(exc).__name__}: {exc}", 1)
        )
        exit_code = issue.exit_code
        blockers = [
            {"code": issue.code, "reason": GATE["blocked"].get(k, str(issue)), "required_input": k}
            for k in issue.required
        ]
        manifest.update(
            status="blocked" if exit_code == 3 else "failed",
            model_stage="not_applicable",
            artifacts=[],
            metrics={},
            blockers=blockers or [{"code": issue.code, "reason": str(issue)}],
            error={"code": issue.code, "reason": str(issue)},
        )
    validate(manifest, result_schema)
    partial = stage / ".manifest.partial"
    partial.write_text(text_json(manifest), encoding="utf-8")
    partial.replace(stage / "result_manifest.json")
    events(
        manifest["status"],
        (
            manifest["error"]["reason"]
            if exit_code
            else "Published the checked artifacts and final manifest."
        ),
        kind="error" if exit_code else "result",
        progress=None if exit_code else 1.0,
    )
    return exit_code


def run(request_path, stage, events):
    if request_path.stat().st_size > 1 << 20:
        raise JobIssue("REQUEST_TOO_LARGE", "Request exceeds 1 MiB.", 2)
    req = read_json(request_path)
    validate(req, read_json(SCHEMAS / "job_request.schema.json"))
    stage = stage.absolute()
    if any(
        p.is_symlink() or bool(getattr(p.stat(), "st_file_attributes", 0) & 0x400)
        for p in (stage, *stage.parents)
        if p.exists()
    ):
        raise JobIssue("INVALID_STAGING", "Staging must use a real directory.", 2)
    stage = stage.resolve()
    if any(
        stage.is_relative_to(ROOT / p)
        for p in ("handoff", "core_resources", "datasets", "core/engines", "core/seismic_nodsim")
    ):
        raise JobIssue(
            "INVALID_STAGING", "Immutable assets and engine sources cannot be staging directories.", 2
        )
    stage.mkdir(parents=True, exist_ok=True)
    if any(stage.iterdir()):
        raise JobIssue("INVALID_STAGING", "Staging must be empty or new for each job.", 2)
    lock = stage / ".running"
    lock.open("x").close()
    try:
        if any(p != lock for p in stage.iterdir()):
            raise JobIssue("INVALID_STAGING", "Another job already owns this directory.", 2)
        return process(req, stage, events)
    finally:
        lock.unlink(missing_ok=True)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capabilities")
    cap.add_argument("--json", action="store_true")
    run_cmd = sub.add_parser("run")
    run_cmd.add_argument("--request", required=True, type=Path)
    run_cmd.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "capabilities":
        print(json.dumps([e.record() for e in ENGINES], ensure_ascii=False))
        return 0
    for variable in (
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OMP_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[variable] = "1"
    events = Events()
    try:
        return run(args.request, args.out, events)
    except (JobIssue, OSError, ValueError, RecursionError) as exc:
        events(
            "rejected",
            str(exc),
            kind="error",
            metrics={"error_code": getattr(exc, "code", "INVALID_REQUEST")},
        )
        return getattr(exc, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())
