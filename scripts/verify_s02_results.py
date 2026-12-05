"""Compare browser-submitted S02 artifacts with scientific references and published pins."""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import numpy as np
from core.io import sha256
from nodsim_solver import simulate

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "core/seismic_nodsim"
ARRAY_KEYS = ("day", "pressure", "saturation", "well_rate", "well_bhp", "well_mode",
              "completion_rate", "completion_phase_rate", "edge_index", "edge_phase_rate",
              "exchange_phase_rate", "inventory", "cumulative_net", "absolute_balance",
              "relative_balance", "saturation_closure")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def array_match(actual, reference):
    for key in ARRAY_KEYS:
        np.testing.assert_array_equal(actual[key], reference[key], err_msg=key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run = load(args.browser / "browser-run.json")
    assert run["passed"] and not run["errors"]
    client = build_opener(ProxyHandler({}))

    def api(route, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(run["base"] + "/api/v1" + route, data=data, headers={"Content-Type": "application/json"})
        with client.open(req, timeout=15) as result:
            return json.load(result)

    folders = {k: args.workspace / "runs" / j / "published" for k, j in run["jobs"].items()}
    for label, published in folders.items():
        manifest = load(published / "result_manifest.json")
        assert manifest["status"] == "succeeded", label
        for artifact in manifest["artifacts"]:
            assert sha256(published / artifact["relative_path"]) == artifact["sha256"], artifact
    assert (folders["builder"] / "network.json").read_bytes() == (KERNEL / "examples/yingmai/network/network.json").read_bytes()
    with np.load(folders["forward"] / "baseline_forward.npz", allow_pickle=False) as actual, np.load(KERNEL / "reference_results/blackoil60/raw.npz", allow_pickle=False) as expected:
        array_match(actual, expected)
        np.testing.assert_allclose(actual["saturation"].sum(axis=2), 1, atol=2e-10, rtol=0)
        forward_metrics = load(folders["forward"] / "baseline_forward.json")["metrics"]
    h = folders["history"]
    history = load(h / "forecast_summary.json")
    benchmark = load(KERNEL / "reference_results/history96/forecast_summary.json")
    for phase in ("history", "prediction"):
        for model in ("prior", "posterior"):
            for key in ("mean_model_nrmse", "coverage_p05_p95", "count"):
                np.testing.assert_allclose(history[phase][model][key], benchmark[phase][model][key], rtol=0, atol=1e-10)
    p = folders["prediction"]
    assert sha256(p / "solver_network.json") == sha256(h / "posterior_network.json")
    assert load(p / "schedule_input.json") == load(h / "forecast_plan.json")
    assert load(p / "parameters_input.json") == load(h / "parameters_input.json")
    predicted = simulate(h / "posterior_network.json", h / "parameters_input.json", h / "forecast_plan.json", load(p / "solver_axes.json")["options"])
    assert predicted["status"] == "success", predicted.get("reason")
    with np.load(p / "baseline_forward.npz", allow_pickle=False) as actual, np.load(h / "posterior_point.npz", allow_pickle=False) as point:
        array_match(actual, predicted)
        array_match(actual, point)
    assert sha256(args.browser / "posterior-export.npz") == sha256(p / "baseline_forward.npz")
    configs = {record["id"]: record for record in api("/projects/yingmai/v2-configs")["items"]}
    for label in ("forward", "history", "prediction"):
        spec = load(folders[label] / "provenance.json")
        pin = spec["reviewed_config"]
        assert configs[pin["id"]]["config_hash"] == pin["sha256"]
        assert configs[pin["id"]]["model_id"] == spec["model_version_id"]
    for overrides, code in (({"data_kind": "field"}, 409), ({"parameters": {"network": "x"}}, 422),
                            ({"model_id": run["models"]["forward"]}, 409)):
        body = {"project_id": "yingmai", "operation": "simulate", "engine_id": "seismic_nodsim.posterior96",
                "model_id": run["models"]["posterior"], "data_kind": "synthetic", **overrides}
        try:
            api("/jobs", body)
        except HTTPError as error:
            assert error.code == code, error.code
        else:
            raise AssertionError(f"Invalid request accepted: {overrides}")
    args.output.write_text(json.dumps({"browser": run, "network_byte_identical": True,
        "array_keys_exact": list(ARRAY_KEYS), "forward_metrics": forward_metrics,
        "history_summary": history, "fresh_posterior_matches_independent": True,
        "checked_config_pins": 3, "field_gate": 409, "unregistered_parameter": 422,
        "incompatible_model": 409}, indent=2), encoding="utf-8")
    print(f"Browser run and scientific outputs verified. {len(ARRAY_KEYS)} arrays per forward check.")


if __name__ == "__main__":
    main()
