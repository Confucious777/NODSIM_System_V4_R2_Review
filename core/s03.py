"""User-configured scientific jobs, backed by the existing NODSIM numerical core."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from math import isfinite

import numpy as np
import yaml

from .io import read_json, sha256, JobIssue
from .registry import ROOT
from .seismic_adapter import KERNEL, publish, publish_solver

BUILDER_CASES = {"carrier": "B_fracture_carrier", "full": "B_full", "near": "B_near_corridors", "remote": "B_near_remote"}
DYNAMIC_OUTPUTS = ("solver_status", "solver_arrays", "run_status", "solver_network", "solver_axes", "parameters_input", "schedule_input")
HISTORY_OUTPUTS = DYNAMIC_OUTPUTS + ("posterior_network", "posterior_arrays", "posterior_state", "posterior_restart", "history_audit", "history_ensembles",
    "forecast_responses", "forecast_summary", "per_well_error", "active_groups", "observations_audit", "sensitivity_screen")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def forecast_schedule(history, future):
    cutoff = history["end_day"]
    events = future["events"]
    require(events and events[0]["day"] == cutoff and future["end_day"] > cutoff,
            "未来制度首个事件须等于历史截止日，预测结束日须更晚")
    return {"end_day": future["end_day"], "events": deepcopy(history["events"] + events)}


def edited_network(network, edits):
    from nodsim_core.network import validate

    result = deepcopy(network)
    objects = {"PV": {str(n["id"]): n for n in result["nodes"]},
               "WI": {r["id"]: r for r in result["completions"]}}
    edges = {f'{r["a"]}:{r["b"]}': r for r in result["links"]}
    objects.update(Tflow=edges, Tex=edges)
    seen = set()
    require(bool(edits), "至少修改一个参数")
    for edit in edits:
        name, identifier, value = edit["parameter"], str(edit["id"]), edit["value"]
        require(name in objects and identifier in objects[name] and (name, identifier) not in seen,
                "参数对象不存在或重复修改")
        require(type(value) in (float, int) and isfinite(value) and (value > 0 if name in ("PV", "WI") else value >= 0),
                "参数数值超出物理范围")
        seen.add((name, identifier))
        target = objects[name][identifier]
        if name == "PV":
            multiplier = value / target["pv"]
            target["pv_by_medium"] = {key: part * multiplier for key, part in target["pv_by_medium"].items()}
            target["pv"] = value
        else:
            target[name] = value
    result["parameter_status"] = "user_edited_unverified"
    validate(result)
    return result


def bounded(value, lower, upper, label, integer=False):
    valid_type = type(value) is int if integer else type(value) in (int, float)
    require(valid_type and isfinite(value) and lower <= value <= upper, f"{label} 应介于 {lower} 与 {upper} 之间")
    return value


def builder_settings(parameters):
    settings = yaml.safe_load((KERNEL / "configs/builder_r1.yaml").read_text(encoding="utf-8-sig"))
    for key, lower, upper in (("nominal_radius_m", 10, 5000), ("medium_interface_penalty", 0, 1000),
                              ("remote_reservoir_limit", 1, 80), ("vug_pool_limit", 0, 80)):
        if key in parameters:
            settings[key] = bounded(parameters[key], lower, upper, key, key.endswith("_limit"))
    if "primary_role_counts" in parameters:
        roles = parameters["primary_role_counts"]
        require(set(roles) == {"C", "F", "Mv"}, "三个介质节点数须完整")
        settings["primary_role_counts"] = {k: bounded(v, 1, 80, k, True) for k, v in roles.items()}
    if "flow_states" in parameters:
        settings["carrier_experiment"]["flow_states"] = bounded(parameters["flow_states"], 1, 40, "输运节点数", True)
    return settings


def solver_options(config):
    opts = config.get("options", {})
    allowed = {"dt", "min_dt", "tol", "max_newton", "backend"}
    require(set(opts) <= allowed, "求解器设置包含未开放字段")
    return opts


def write_forward(path, result):
    require(result["status"] == "success", str(result.get("reason")))
    np.savez_compressed(path / "baseline_forward.npz", **{k: v for k, v in result.items() if isinstance(v, np.ndarray)})
    (path / "baseline_forward.json").write_text(json.dumps({key: result[key] for key in (
        "status", "reason", "metrics", "well_names", "completion_ids", "attempts")}, allow_nan=False), "utf8")


def dynamic_outputs(out, path, source, result, parameters, schedule, options, mode, fit=None, *, scope="synthetic"):
    write_forward(path, result)
    for file, value in (("parameters_input.json", parameters), ("schedule_input.json", schedule)):
        (path / file).write_text(json.dumps(value, allow_nan=False), "utf8")
    publish_solver(out, path, source, options, fit)
    for role, name in (("solver_status", "baseline_forward.json"), ("solver_arrays", "baseline_forward.npz")):
        publish(out, role, path / name)
    out.json("run_status", "status.json", {"mode": mode, "scope": scope, "status": "success"})
    return result["metrics"]


def engineering_forward(bound, out, emit):
    from nodsim_core.network import load
    from nodsim_solver import simulate

    network = load(bound["network"])
    parameters = read_json(bound["engineering_parameters"])
    schedule = read_json(bound["engineering_schedule"])
    options = read_json(bound["engineering_options"])
    require(parameters["provenance"]["scope"] == "field_engineering_forward", "工程正演来源不匹配")
    emit("solver", "Running the registered Yingmai engineering well schedule")
    with TemporaryDirectory(prefix="tn-forward-", dir=out.directory) as name:
        checkpoint=Path(name)/"history_restart.npz"
        result = simulate(network, parameters, schedule, {**options, "checkpoint":checkpoint, "checkpoint_final_only":True})
        require(result["status"] == "success" and result["metrics"]["final_day"] == schedule["end_day"],
                str(result.get("reason") or "正演未到达指定结束日"))
        publish(out,"history_restart",checkpoint)
        return dynamic_outputs(out, Path(name), bound["network"], result, parameters, schedule, options,
                               "forward", scope="field_engineering_forward")


def state_at(result, day):
    choices = np.flatnonzero(np.isclose(result["day"], day, rtol=0, atol=1e-10))
    require(len(choices) == 1, "历史截止时刻无唯一保存点")
    i = int(choices[0])
    return {"day": np.asarray(day), **{key: result[key][i] for key in (
        "pressure", "saturation", "component_concentration", "inventory", "rs", "rv", "pv", "cumulative_net")}}


def full_history(net, base, plan, config, options, path, out, emit):
    from nodsim_cpu.pool import PersistentForwardPool
    from nodsim_history import history_match
    from nodsim_history.observations import schedule_for
    from nodsim_history.parameterization import Parameterization
    from nodsim_history.diagnostics import normalized_ensemble, per_series
    from nodsim_history.uncertainty import bands
    from nodsim_solver import simulate
    import pandas as pd

    cutoff = plan["end_day"]
    fit = config["fit"]
    members = bounded(fit["members"], 3, 250, "集合成员", True)
    workers = bounded(fit["workers"], 1, min(members, __import__("os").cpu_count() or 1), "CPU 进程", True)
    iterations = bounded(fit["iterations"], 1, 16, "ES-MDA 轮数", True)
    seed = bounded(fit["seed"], 0, 2**32-1, "随机种子", True)
    require(fit.get("threads", 1) == 1, "持久进程池使用单 BLAS 线程")
    require(not base.get("multipliers"), "先将基础倍率保存到网络参数版本")
    groups = config["groups"]
    space = Parameterization(net, groups)
    require(bool(config["observations"]) and all(0 <= row["day"] <= cutoff for row in config["observations"]),
            "历史观测必须位于所选起算日与截止日之间")
    emit("full_history", f"ES-MDA uses {members} members, {workers} processes and {iterations} updates")
    # The existing History interface uses an upper bound beyond the assimilation cutoff.
    # Its internal schedule_for clips all actual solves at cutoff.
    enclosing = {**plan, "end_day": cutoff + max(1.0, abs(cutoff) * 0.001)}
    kwargs = dict(history_end=cutoff, options=options, members=members, alphas=[float(iterations)] * iterations,
                  seed=seed, workers=workers)
    if workers == 1:
        fit_result = history_match(net, base, enclosing, config["observations"], groups, **kwargs)
    else:
        with PersistentForwardPool(workers) as pool:
            fit_result = history_match(net, base, enclosing, config["observations"], groups, forward_batch=pool, **kwargs)
    require(fit_result["status"] == "success", "ES-MDA 存在未恢复的集合成员")
    rows = fit_result["rows"]
    stages = fit_result["stages"]
    responses = [stages[0]["responses"], stages[-1]["responses"]]
    observation = np.asarray([r["value"] for r in rows])
    sigma = np.asarray([r["sigma"] for r in rows])
    detail = [bands(values) for values in responses]
    summary = {"scope": "synthetic", "mode": "all_history", "history_end": cutoff, "end_day": cutoff,
               "history": {name: {**normalized_ensemble(r, observation, sigma), "count": len(rows)}
                           for name, r in zip(("prior", "posterior"), responses)}}
    paired = [r | {f"{name}_{key}": float(value[i]) for name, band in zip(("prior", "posterior"), detail)
                  for key, value in band.items()} for i, r in enumerate(rows)]
    errors = per_series(rows, detail[0]["mean"], detail[1]["mean"])
    for error in errors:
        intervals = sorted((row for row in paired if row["kind"] == error["kind"] and row["location"] == error["location"]
                            and row.get("start_day") is not None), key=lambda row: row["start_day"])
        if intervals and all(left["day"] <= right["start_day"] for left, right in zip(intervals, intervals[1:])):
            key = error["stage"] + "_mean"
            error["cumulative_bias_sm3"] = sum((row[key] - row["value"]) * (row["day"] - row["start_day"]) for row in intervals)
    for role, filename, records in (("forecast_responses", "responses.csv", paired),
                                    ("observations_audit", "observations_audit.csv", fit_result["audit"]),
                                    ("per_well_error", "per_well_error.csv", errors)):
        pd.DataFrame(records).to_csv(out.directory / filename, index=False, encoding="utf-8-sig")
        out.register(role, filename)
    out.npz("history_ensembles", "history_ensembles.npz", {"prior": fit_result["prior"], "posterior": fit_result["posterior"],
        "history_parameters": np.stack([r["members"] for r in stages]), "history_response": np.stack([r["responses"] for r in stages])})
    out.json("history_audit", "history_audit.json", {"iterations": fit_result["iterations"], "observations": fit_result["audit"],
        "attempts": [r["attempts"] for r in stages], "workers": workers, "threads": 1})
    out.json("forecast_summary", "history_summary.json", summary)
    out.json("active_groups", "active_groups.json", groups)
    out.json("sensitivity_screen", "sensitivity_screen.json", {"groups": fit_result["sensitivity"]})
    posterior = space.posterior_network(np.mean(fit_result["posterior"], axis=0))
    posterior["parameter_status"] = "synthetic_posterior_log_ensemble_mean"
    out.json("posterior_network", "posterior_network.json", posterior)
    history_plan = schedule_for(plan, cutoff, rows)
    checkpoint = path / "posterior_restart.npz"
    representative = simulate(posterior, base, history_plan,
                              {**options, "checkpoint": checkpoint, "checkpoint_final_only": True})
    require(representative["status"] == "success", str(representative.get("reason")))
    out.npz("posterior_arrays", "posterior_point.npz", {key: value for key, value in representative.items() if isinstance(value, np.ndarray)})
    out.npz("posterior_state", "history_cutoff_state.npz", state_at(representative, cutoff))
    publish(out, "posterior_restart", checkpoint)
    metrics = dynamic_outputs(out, path, out.directory / "posterior_network.json", representative, base,
                              history_plan, options, "all_history", fit)
    return {**metrics, "history_end": cutoff, "observations_used": len(rows), "members": members, "workers": workers,
            "history_prior_nrmse": summary["history"]["prior"]["mean_model_nrmse"],
            "history_posterior_nrmse": summary["history"]["posterior"]["mean_model_nrmse"]}


def run(case, config, bound, out, emit):
    from nodsim_core.network import load, validate
    from nodsim_solver import simulate
    from nodsim_builder.stage_a_figures import export_vtp

    with TemporaryDirectory(prefix="s03-", dir=out.directory) as name:
        path = Path(name)
        if case in ("build", "edit"):
            if case == "build":
                from nodsim_builder.stage_a_r1 import run as build

                cfg = path / "builder.yaml"
                cfg.write_text(yaml.safe_dump(builder_settings(config["builder"])), "utf8")
                emit("builder", "Run the audited Builder with user settings")
                build(KERNEL, cfg, path / "builder")
                selected = path / "builder" / BUILDER_CASES[config["candidate"]]
                network = load(selected / "network.json")
                publish(out, "source_mapping", selected / "source_mapping.npz", domain="nominal_m")
                publish(out, "well_trajectory", KERNEL / "examples/yingmai/builder_inputs/well_trajectory.csv", domain="nominal_m")
            else:
                network = edited_network(load(bound["network"]), config["edits"])
            (out.directory / "network.json").write_text(json.dumps(network, ensure_ascii=False, allow_nan=False), "utf8")
            out.register("network", "network.json", coordinate_domain="nominal_m")
            export_vtp(network, out.directory / "network.vtp")
            out.register("network_vtp", "network.vtp", coordinate_domain="nominal_m")
            return validate(network)
        net = load(bound["network"])
        if case == "future":
            plan = forecast_schedule(read_json(bound["schedule_input"]), config["schedule"])
            base = read_json(bound["parameters_input"])
            options = read_json(bound["solver_axes"])["options"]
            cutoff = read_json(bound["schedule_input"])["end_day"]
            checkpoint = bound.get("posterior_restart")
            result = simulate(net, base, plan, {**options, "restart": checkpoint} if checkpoint else options)
            require(result["status"] == "success", str(result.get("reason")))
            with np.load(bound["posterior_state"], allow_pickle=False) as expected:
                for key, value in state_at(result, cutoff).items():
                    np.testing.assert_array_equal(value, expected[key], err_msg=key)
            return {**dynamic_outputs(out, path, bound["network"], result, base, plan, options, "future"),
                    "history_end": cutoff, "history_state_exact": True, "used_restart": bool(checkpoint)}
        base, plan = config["parameters"], config["schedule"]
        require("pvt_tables" in base["physics"] or config.get("synthetic_pvt") is True,
                "需要明确 PVT 表或合成 PVT 选项")
        options = solver_options(config)
        if case == "history":
            return full_history(net, base, plan, config, options, path, out, emit)
        result = simulate(net, base, plan, options)
        return dynamic_outputs(out, path, bound["network"], result, base, plan, options, "forward")
