"""Read scenario-time diagnostics from published RC forecast arrays."""

from zipfile import ZipFile

import numpy as np

from core.io import read_json
from .store import Fault


def fraction(numerator, denominator):
    return [float(a / b) if b > 0 else None for a, b in zip(numerator, denominator)]


def production_series(day, rates):
    """Standard-volume rates and cumulative quantities on the published solver time axis."""
    if (day.dtype.kind not in 'fiu' or rates.dtype.kind not in 'fiu' or day.ndim != 1 or day.size == 0
            or not np.isfinite(day).all() or np.any(day[1:] <= day[:-1]) or rates.ndim != 3
            or rates.shape[0] != len(day) or rates.shape[1] == 0 or rates.shape[2] != 3 or not np.isfinite(rates).all()):
        raise ValueError('方案产注数组或时间轴无效')
    rates = rates.astype(float, copy=False)
    production = np.maximum(0., -rates[:, :, :2]).sum(axis=1)
    oil = np.r_[0., np.cumsum(production[1:, 1] * np.diff(day))]
    water_injected = np.r_[0., np.cumsum(np.maximum(0., rates[1:, :, 0]).sum(axis=1) * np.diff(day))]
    if not np.isfinite(np.r_[production.ravel(), oil, water_injected]).all():
        raise ValueError('方案产注累计量超出有限数值范围')
    return {
        'oil_sm3': oil.tolist(), 'water_injected_sm3': water_injected.tolist(),
        'water_cut_pct': fraction(100 * production[:, 0], production.sum(axis=1)),
        'oil_per_water': fraction(oil, water_injected),
    }


def scenario_series(job, files):
    if not job["engine_id"].startswith("seismic_nodsim.rc_plans_") or not {"comparison", "scenario_arrays"}.issubset(files):
        raise Fault(409, "SCENARIO_VIEW", "当前任务没有已发布的开发方案数值成果")
    summary = read_json(files["comparison"])
    results = []
    with ZipFile(files["scenario_arrays"]) as bundle:
        for index, trial in enumerate(summary["trials"]):
            if "days" not in trial:
                continue
            member = f"plan_{index + 1:02}.npz"
            if member not in bundle.namelist():
                raise Fault(409, "SCENARIO_VIEW", "登记方案缺少对应的数值数组")
            with bundle.open(member) as stream, np.load(stream, allow_pickle=False) as arrays:
                day = arrays["day"]
                rates = arrays["well_rate"]
            try:
                metrics = production_series(day, rates)
            except ValueError as exc:
                raise Fault(409, "SCENARIO_VIEW", str(exc)) from exc
            if not np.array_equal(day - day[0], trial["days"]):
                raise Fault(409, "SCENARIO_VIEW", "方案时间轴与登记成果不一致")
            results.append({"index": index, "name": trial["name"], "days": trial["days"], **metrics})
    return {"job_id": job["id"], "model_id": job["model_id"], "source": files["scenario_arrays"].name,
            "units": {"water_cut_pct": "%", "oil_per_water": "sm³/sm³", "oil_sm3": "sm³", "water_injected_sm3": "sm³"},
            "series": results}
