"""Bind fixed, digest-pinned scientific cases to the existing job output contract."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .io import JobIssue, read_json, sha256, text_json
from .registry import ROOT, TN_FORWARD_ENGINE, TN_FORWARD_FILES

KERNEL = ROOT / "core/seismic_nodsim"
NETWORK = KERNEL / "examples/yingmai/network/network.json"
FORWARD = {
    "solver_status": "baseline_forward.json",
    "solver_arrays": "baseline_forward.npz",
    "run_status": "status.json",
}
HISTORY = {
    "history_audit": "history_audit.json",
    "history_ensembles": "history_ensembles.npz",
    "forecast_audit": "forecast_audit.json",
    "forecast_summary": "forecast_summary.json",
    "forecast_responses": "responses.csv",
    "posterior_network": "posterior_network.json",
    "posterior_arrays": "posterior_point.npz",
    "forecast_plan": "forecast_plan.json",
}


def publish(out, role, source, *, domain=None):
    shutil.copyfile(source, out.directory / source.name)
    out.register(role, source.name, coordinate_domain=domain)


def network_result(out, source):
    from nodsim_core.network import load, validate

    network = load(source)
    counts = validate(network)
    publish(out, "network", source, domain="nominal_m")
    return {**counts, "algorithm_version": "2.0.0", "coordinate_status": network.get("coordinate_status"),
            "parameter_status": network.get("parameter_status")}


def resolve_published_inputs(req, stage):
    binding = req.get("scientific_binding")
    engine = req["engine_id"]
    if engine == TN_FORWARD_ENGINE:
        return resolve_engineering_inputs(req, stage, binding)
    if binding and "field_review_key" in binding:
        raise JobIssue("SCIENTIFIC_BINDING", "Field inputs must use their registered engine", 3)
    expected = {"seismic_nodsim.blackoil60": {"network"},
                "seismic_nodsim.posterior96": {"posterior_network", "parameters_input", "forecast_plan"}}
    generic = engine.startswith("seismic_nodsim.s03_") and not engine.endswith("s03_build")
    if not binding and engine != "seismic_nodsim.posterior96" and not generic:
        return {}
    required_roles = expected.get(engine)
    if generic and binding:
        roles = set(binding["roles"])
        future = {"posterior_network", "parameters_input", "schedule_input", "solver_axes", "posterior_state"}
        candidates = (future, future | {"posterior_restart"}) if engine.endswith("s03_future") else ({"network"}, {"posterior_network"})
        required_roles = roles if roles in candidates else None
    if (not binding or set(binding["roles"]) != required_roles or stage.name != "staging"
            or stage.parent.name != req["job_id"] or stage.parent.parent.name != "runs"):
        raise JobIssue("SCIENTIFIC_BINDING", "Missing or incompatible published input binding", 3)
    folder = stage.parent.parent / binding["source_job_id"] / "published"
    if folder.resolve() != folder or not folder.is_dir():
        raise JobIssue("SCIENTIFIC_BINDING", "Published input directory unavailable", 3)
    source = read_json(folder / "result_manifest.json")
    provenance = read_json(folder / "provenance.json")
    required_source = "builder48" if engine.endswith("blackoil60") else "history96"
    if (source["status"] != "succeeded" or source["job_id"] != binding["source_job_id"] or
            provenance["project_id"] != req["project_id"] or
            (not generic and provenance["engine_id"] != "seismic_nodsim." + required_source) or
            (generic and provenance["engine_id"] not in {"seismic_nodsim.s03_build", "seismic_nodsim.s03_edit",
                "seismic_nodsim.s03_history", "seismic_nodsim.builder48", "seismic_nodsim.history96", "seismic_nodsim.rc_builder"})):
        raise JobIssue("SCIENTIFIC_BINDING", "Published input does not match project or engine", 3)
    paths = {}
    for role, pin in binding["roles"].items():
        record = next((r for r in source["artifacts"] if r["role"] == role), None)
        if not record or record["sha256"] != pin:
            raise JobIssue("SCIENTIFIC_BINDING", f"Unexpected digest for {role}", 3)
        path = folder / record["relative_path"]
        if path.resolve().parent != folder or not path.is_file() or sha256(path) != pin:
            raise JobIssue("SCIENTIFIC_BINDING", f"Published {role} failed SHA-256 verification", 3)
        paths[role] = path
    if generic and "posterior_network" in paths:
        paths["network"] = paths["posterior_network"]
    return paths


def resolve_engineering_inputs(req, stage, binding):
    if (not binding or "field_review_key" not in binding or set(binding["roles"]) != set(TN_FORWARD_FILES)
            or stage.name != "staging" or stage.parent.name != req["job_id"] or stage.parent.parent.name != "runs"):
        raise JobIssue("SCIENTIFIC_BINDING", "Engineering input binding does not match the job", 3)
    key = binding["field_review_key"]
    root = stage.parent.parent.parent / "field-review"
    folder = root / key
    document = folder / "field_preparation.json"
    if (folder.resolve() != folder or not document.is_file() or document.resolve() != document
            or sha256(document) != key or req["model_version_id"] != f"{req['project_id']}-s04-prior-{key[:12]}"):
        raise JobIssue("SCIENTIFIC_BINDING", "Engineering input revision does not match the model", 3)
    review = read_json(document)
    if "engineering_forward" not in review:
        raise JobIssue("SCIENTIFIC_BINDING", "The model revision has no registered engineering schedule", 3)
    paths = {}
    for role, name in TN_FORWARD_FILES.items():
        path = folder / name
        pin = binding["roles"][role]
        if (not path.is_file() or path.resolve() != path or review["provenance"].get(name) != pin or sha256(path) != pin):
            raise JobIssue("SCIENTIFIC_BINDING", f"Engineering input changed: {name}", 3)
        paths[role] = path
    return paths


def publish_solver(out, path, source, settings, fit=None):
    from nodsim_core.network import load
    import numpy as np

    network = load(source)
    (out.directory / "solver_network.json").write_bytes(source.read_bytes())
    out.register("solver_network", "solver_network.json", coordinate_domain="nominal_m")
    meta = read_json(path / "baseline_forward.json")
    nodes = [n["id"] for n in network["nodes"]]
    links = [[e["a"], e["b"]] for e in network["links"]]
    by_completion = {p["id"]: p for p in network["completions"]}
    completions = [by_completion[k] for k in meta["completion_ids"]]
    with np.load(path / "baseline_forward.npz", allow_pickle=False) as arrays:
        if (list(meta["well_names"]) != network["wells"] or nodes != list(range(len(nodes))) or
                arrays["pressure"].shape != (len(arrays["day"]), len(nodes)) or
                not np.array_equal(arrays["edge_index"], links) or
                not np.array_equal(arrays["completion_nodes"], [p["node"] for p in completions])):
            raise ValueError("Solver axes disagree with the bound input network")
    out.json("solver_axes", "solver_axes.json", {
        "node_ids": nodes, "edge_endpoints": links, "well_names": meta["well_names"],
        "completion_ids": meta["completion_ids"], "completion_wells": [p["well"] for p in completions],
        "components": ["water", "oil", "gas"], "phases": ["water", "oil", "gas"],
        "options": settings, "fit": fit, "network_sha256": sha256(source),
    })
    publish(out, "parameters_input", path / "parameters_input.json")
    publish(out, "schedule_input", path / "schedule_input.json")


def run_case(case, out, emit, *, bound=None):
    from nodsim_handover import run_config

    emit("scientific_start", f"Seismic-NODSIM V2.0.0: {case}")
    if case == "load48":
        return network_result(out, NETWORK)
    bound = bound or {}
    filename = {"builder48": "static", "blackoil60": "blackoil60", "history96": "history96",
                "predict96": "predict", "posterior96": "history96"}[case]
    config = KERNEL / "configs" / (filename + ".json")
    settings = read_json(config)
    source = (config.parent / settings["network"]).resolve() if "network" in settings else None
    if case == "blackoil60" and bound:
        source = bound["network"]
        if sha256(source) != sha256(NETWORK):
            raise JobIssue("SCIENTIFIC_BINDING", "Built network does not match the reviewed 60-day input", 3)
    if case == "posterior96":
        if not bound:
            raise JobIssue("SCIENTIFIC_BINDING", "A current history result is required", 3)
        source = bound["posterior_network"]
    with TemporaryDirectory(prefix="seismic-", dir=out.directory) as scratch:
        if case in ("blackoil60", "posterior96") and bound:
            parameters = bound.get("parameters_input") or (config.parent / settings["parameters"]).resolve()
            schedule = bound.get("forecast_plan") or (config.parent / settings["schedule"]).resolve()
            config = Path(scratch) / "bound.json"
            config.write_text(text_json({"mode": "predict" if case == "posterior96" else "forward",
                "scope": "synthetic", "network": str(source), "parameters": str(parameters),
                "schedule": str(schedule), "options": settings["options"]}), "utf8")
        path = run_config(config, Path(scratch) / "run")
        if case == "builder48":
            selected = path / "builder/B_fracture_carrier"
            result = network_result(out, selected / "network.json")
            from nodsim_builder.stage_a_figures import export_vtp
            from nodsim_core.network import load

            filename = "network.vtp"
            export_vtp(load(selected / "network.json"), out.directory / filename)
            out.register("network_vtp", filename, coordinate_domain="nominal_m")
            publish(out, "source_mapping", selected / "source_mapping.npz", domain="nominal_m")
            publish(out, "builder_status", path / "status.json", domain="nominal_m")
            publish(out, "well_trajectory", KERNEL / "examples/yingmai/builder_inputs/well_trajectory.csv", domain="nominal_m")
        else:
            result = {**read_json(path / "baseline_forward.json")["metrics"], "algorithm_version": "2.0.0"}
            for role, name in FORWARD.items():
                publish(out, role, path / name)
            publish_solver(out, path, source, settings["options"], settings.get("fit") if case == "history96" else None)
            if case == "history96":
                for role, name in {**HISTORY, "active_groups": "active_groups.json",
                    "sensitivity_screen": "sensitivity_screen.json", "per_well_error": "per_well_error.csv",
                    "observations_audit": "observations_audit.csv", "posterior_status": "posterior_point.json",
                    "forecast_ensemble_responses": "ensemble_responses.npz"}.items():
                    publish(out, role, path / name)
                summary = read_json(path / "forecast_summary.json")
                for period in ("history", "prediction"):
                    for label in ("prior", "posterior"):
                        result[f"{period}_{label}_nrmse"] = summary[period][label]["mean_model_nrmse"]
                name = "scientific_figures.zip"
                figures = sorted((path / "figures").glob("*.png"))
                if len(figures) != 13:
                    raise RuntimeError(f"Expected 13 scientific figures, got {len(figures)}")
                with ZipFile(out.directory / name, "w", ZIP_DEFLATED) as archive:
                    for figure in figures:
                        archive.write(figure, figure.name)
                out.register("scientific_figures", name)
            elif case == "predict96":
                publish(out, "posterior_network", KERNEL / "reference_results/history96/posterior_network.json")
    emit("scientific_complete", f"Seismic-NODSIM published {case}")
    return result
