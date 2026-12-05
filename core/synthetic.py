"""Reproduce the two supplied synthetic jobs with the existing fully implicit core."""

import numpy as np

from .io import JobIssue, read_json


def run_wells(config, assets, out, emit):
    from .engines.physics import Completion, synthetic
    from .engines.well_control import Control, ScheduledNetwork, run_schedule

    case = read_json(assets["synthetic_case"])[config["sample_id"]]
    schedule_source = "pinned synthetic case"
    if "events" in config:
        schedule_source = "request.config.events"
        case = {**case, "events": config["events"]}
    days = [e["day"] for e in case["events"]]
    if days[0] != 0.0 or any(b <= a for a, b in zip(days, days[1:])) or days[-1] >= case["end_day"]:
        raise JobIssue(
            "INVALID_SCHEDULE",
            "Event days must start at zero and increase within the synthetic case interval.",
            2,
        )
    seed = synthetic()
    model = ScheduledNetwork(seed.nodes, seed.connections, seed.pvt, seed.relperm, seed.options)
    model.state = seed.state.copy()
    events = []
    for event in case["events"]:
        controls = []
        for well in event["wells"]:
            pairs = [] if well["control"] == "shut" else case["completions"][well["well"]]
            perforations = tuple(Completion(node, wi) for node, wi in pairs)
            controls.append(
                Control(
                    well["well"], well["control"], well["target"], perforations, well.get("bhp_limit")
                )
            )
        try:
            model.apply_controls(controls)
        except ValueError as exc:
            raise JobIssue("INVALID_SCHEDULE", str(exc), 2) from exc
        events.append((event["day"], tuple(controls)))
    result = run_schedule(model, events, case["end_day"], config["dt_days"])
    rate_columns = ["water_sc_m3d", "oil_sc_m3d", "gas_sc_m3d"]
    if (
        result.empty
        or not np.isfinite(result[rate_columns + ["max_component_balance"]].to_numpy()).all()
    ):
        raise ArithmeticError("Invalid well solve output")
    maximum = float(result.max_component_balance.max())
    if maximum >= 1e-8:
        raise ArithmeticError("Synthetic component-balance regression failed")
    result.to_csv(out.directory / "well_series.csv", index=False, encoding="utf-8")
    out.register(
        "well_series",
        "well_series.csv",
        {
            "time": "d",
            "bhp": "MPa",
            "oil_water_gas": "surface m3/d",
            "max_component_balance": "relative",
        },
    )
    balances = (
        result[["start_day", "end_day", "max_component_balance"]].drop_duplicates().to_dict("records")
    )
    out.csv(
        "well_balance", "well_balance.csv", balances, {"time": "d", "max_component_balance": "relative"}
    )
    out.json(
        "well_controls",
        "well_controls.json",
        {
            **case,
            "dt_days": config["dt_days"],
            "completion_node_index_base": 0,
            "schedule_source": schedule_source,
            "gravity": False,
            "reverse_flow": False,
            "rate_convention": "positive magnitude per well direction",
        },
    )
    return {
        "case": "synthetic_only",
        "well_rows": len(result),
        "steps": len(balances),
        "event_days": [e["day"] for e in case["events"]],
        "end_day": case["end_day"],
        "wells": sorted(result.well.unique().tolist()),
        "active_modes": sorted(result.active_mode.unique().tolist()),
        "max_component_balance": maximum,
        "gravity": False,
        "crossflow": False,
        "dynamic_3d_available": False,
    }


def run_esmda(config, assets, out, emit):
    from .engines.esmda import equal_inflation_factors, esmda_update
    from .engines.physics import synthetic, run_steps

    case = read_json(assets["synthetic_case"])[config["sample_id"]]
    fit = case["fit_steps"]
    total = fit + case["holdout_steps"]
    dt = case["time_step_days"]
    alpha = equal_inflation_factors(config["iterations"])
    rng = np.random.default_rng(config["seed"])
    truth = np.log(case["truth_multiplier"])
    bounds = np.log(case["multiplier_bounds"])
    sigma = np.full(fit, case["observation_sd_mpa"])

    def forecast(log_scale, steps):
        network = synthetic(float(np.exp(log_scale)))
        states = run_steps(network, steps, dt)
        return np.array([s["pressures_mpa"][0] - s["pressures_mpa"][1] for s in states])

    observed = forecast(truth, total)
    prior = rng.normal(case["prior_log_mean"], case["prior_log_sd"], size=(1, config["ensemble_size"]))
    ensemble = prior.copy()
    parameter_history = [ensemble[0].copy()]
    updates = []
    for cycle, inflation in enumerate(alpha, 1):
        response = np.stack([forecast(value, fit) for value in ensemble[0]], axis=1)
        # Exactly three history observations enter the update. The two later steps
        # are evaluated only after all ensemble updates have finished.
        ensemble = np.clip(
            esmda_update(ensemble, response, observed[:fit], sigma, float(inflation), rng), *bounds
        )
        parameter_history.append(ensemble[0].copy())
        updates.append(
            {
                "iteration": cycle,
                "alpha": float(inflation),
                "forecast_fit_rmse_mpa": float(
                    np.sqrt(np.mean((response.mean(1) - observed[:fit]) ** 2))
                ),
                "updated_mean_log_multiplier": float(ensemble.mean()),
            }
        )
        emit(
            "assimilation_update",
            f"Completed ES-MDA update {cycle} of {len(alpha)}.",
            metrics={
                "completed_updates": cycle,
                "total_updates": len(alpha),
                "members": config["ensemble_size"],
            },
        )
    # The upstream summary evaluates the forward model at the mean log parameter.
    before = forecast(prior.mean(), total)
    after = forecast(ensemble.mean(), total)

    def rmse(pred, mask):
        return float(np.sqrt(np.mean((pred[mask] - observed[mask]) ** 2)))

    metrics = {
        "case": "synthetic_only",
        "truth_multiplier": float(np.exp(truth)),
        "prior_multiplier": float(np.exp(prior.mean())),
        "posterior_multiplier": float(np.exp(ensemble.mean())),
        "ensemble_members": config["ensemble_size"],
        "iterations": len(alpha),
        "seed": config["seed"],
        "alpha": alpha.tolist(),
        "observation_sigma_mpa": sigma.tolist(),
        "fit_steps": fit,
        "holdout_steps": total - fit,
        "fit_rmse_before_mpa": rmse(before, slice(fit)),
        "fit_rmse_after_mpa": rmse(after, slice(fit)),
        "holdout_rmse_before_mpa": rmse(before, slice(fit, None)),
        "holdout_rmse_after_mpa": rmse(after, slice(fit, None)),
        "member_forward_runs": int(len(alpha) * prior.size),
        "prediction_convention": "forward at ensemble mean log multiplier",
    }
    series = [
        {
            "time_day": dt * (i + 1),
            "use": "history" if i < fit else "holdout",
            "truth_pressure_drop_mpa": observed[i],
            "prior_mean_prediction": before[i],
            "posterior_mean_prediction": after[i],
        }
        for i in range(total)
    ]
    out.csv(
        "history_series", "synthetic_history.csv", series, {"time_day": "d", "pressure_drop": "MPa"}
    )
    out.npz(
        "ensemble_parameters",
        "ensemble_parameters.npz",
        {
            "log_multiplier_by_update": np.stack(parameter_history),
            "alpha": alpha,
            "member_id": np.arange(1, prior.size + 1),
            "fit_step_id": np.arange(1, fit + 1),
            "holdout_step_id": np.arange(fit + 1, total + 1),
        },
        "dimensionless",
    )
    out.json(
        "assimilation_metrics", "assimilation_metrics.json", {"metrics": metrics, "updates": updates}
    )
    return metrics
