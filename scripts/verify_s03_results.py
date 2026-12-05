"""Verify the browser S03 case and solve the combined schedule independently."""

import argparse
import csv
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import numpy as np
from core.io import sha256
from core.s03 import forecast_schedule, state_at
from nodsim_solver import simulate


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, default=Path("evidence/s03"), nargs="?")
    args = parser.parse_args()
    root = args.root
    run = load(root / "browser/browser-run.json")
    assert run["passed"] and not run["errors"]
    files = {name: root / "browser-workspace/runs" / identifier for name, identifier in run["jobs"].items()}
    published = {name: folder / "published" for name, folder in files.items()}
    manifest = {label: load(folder / "result_manifest.json") for label, folder in published.items()}
    requests = {label: load(folder / "request.json") for label, folder in files.items()}
    for key, summary in manifest.items():
        assert summary["status"] == "succeeded", key
        for artifact in summary["artifacts"]:
            path = published[key] / artifact["relative_path"]
            assert artifact["sha256"] == sha256(path) and artifact["size_bytes"] == path.stat().st_size
    built, edited = (load(published[label] / "network.json") for label in ("build", "edit"))
    assert len(built["nodes"]) == len(edited["nodes"]) == 52
    assert requests["build"]["config"]["builder"]["nominal_radius_m"] == 455
    assert edited["nodes"][0]["pv"] == built["nodes"][0]["pv"] * 1.10
    assert edited["nodes"][1:] == built["nodes"][1:]
    assert requests["forward"]["scientific_binding"]["roles"]["network"] == sha256(published["edit"] / "network.json")
    f, h, p = (published[k] for k in ("forward", "history", "future"))
    assert sha256(f / "solver_network.json") == sha256(published["edit"] / "network.json")
    assert requests["forward"]["config"]["parameters"]["initial"]["pressure"] == 21
    assert requests["forward"]["config"]["parameters"]["physics"]["water_mu"] == .56
    assert "multipliers" not in load(h / "parameters_input.json")
    assert sha256(p / "solver_network.json") == sha256(h / "posterior_network.json")
    with (h / "observations_audit.csv").open(encoding="utf-8-sig") as stream:
        audit = list(csv.DictReader(stream))
    assert len(audit) == 24 and all(row["period"] == "history" and row["status"] == "used" for row in audit)
    history, future, combined = load(h / "schedule_input.json"), requests["future"]["config"]["schedule"], load(p / "schedule_input.json")
    assert forecast_schedule(history, future) == combined
    assert history["end_day"] == 12 and future["end_day"] == 18
    assert history["events"][0]["wells"]["W-D"]["target"] == 17
    assert future["events"][0]["wells"]["W-D"]["target"] == 16
    bypass = simulate(h / "posterior_network.json", h / "parameters_input.json", p / "schedule_input.json", load(p / "solver_axes.json")["options"])
    assert bypass["status"] == "success", bypass.get("reason")
    keys = ("day","pressure","saturation","rs","rv","pv","component_concentration","inventory","cumulative_net",
            "absolute_balance","relative_balance","well_rate","well_bhp","completion_rate","edge_phase_rate","exchange_phase_rate")
    with np.load(p / "baseline_forward.npz", allow_pickle=False) as actual, np.load(h / "history_cutoff_state.npz", allow_pickle=False) as cutoff:
        for key in keys:
            np.testing.assert_array_equal(actual[key], bypass[key], err_msg=key)
        state = state_at(actual, history["end_day"])
        for key, value in state.items():
            np.testing.assert_array_equal(cutoff[key], value, err_msg=key)
        assert actual["day"][-1] == 18.0
        assert np.isfinite(actual["pressure"]).all()
        np.testing.assert_allclose(actual["saturation"].sum(axis=2), 1.0, atol=1e-8, rtol=0)
        assert float(np.max(actual["relative_balance"])) < 1e-8
    assert sha256(root / "browser/future-browser-export.npz") == sha256(p / "baseline_forward.npz")
    http = build_opener(ProxyHandler({}))

    def api(route, body=None):
        req = Request(run["base"] + "/api/v1" + route, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type":"application/json"})
        with http.open(req, timeout=15) as result:
            return json.load(result)

    configs = {record["id"]: record for record in api("/projects/yingmai/v2-configs")["items"]}
    for job in requests.values():
        pin = job["reviewed_config"]
        assert configs[pin["id"]]["config_hash"] == pin["sha256"]
    for code, changes in ((409, {"data_kind":"field"}),(409,{"model_id":run["models"]["edited"]})):
        try:
            api("/jobs", {"project_id":"yingmai", "operation":"simulate", "engine_id":"seismic_nodsim.s03_future",
                "model_id":run["models"]["posterior"], "data_kind":"synthetic", "parameters":requests["future"]["config"], **changes})
        except HTTPError as error:
            assert error.code == code
        else:
            raise AssertionError("Expected scientific gate")
    model_id = run["models"]["posterior"]
    source = api("/models/"+model_id+"/scientific?project_id=yingmai&id=0")
    assert source["object"]["source_ownership"]["geometry_patches"] > 0
    model_id = run["models"]["edited"]
    csv_body = {"kind":"schedule","model_id":model_id,"project_id":"yingmai","origin":"2000-01-01",
        "end_date":"2000-01-13","table":{"text":"date,well,mode,target,unit\n2000-01-01,W-D,produce_bhp,170,bar\n"}}
    assert api("/s03/table-preview", csv_body)["data"]["events"][0]["wells"]["W-D"]["target"] == 17.0
    result = {"browser":run, "future_arrays_identical":keys, "cutoff_state_identical":list(state),
              "build_metrics":manifest["build"]["metrics"], "forward_metrics":manifest["forward"]["metrics"],
              "history_metrics":manifest["history"]["metrics"], "future_metrics":manifest["future"]["metrics"],
              "pins_verified":len(requests), "field_gate":409, "incompatible_posterior_gate":409, "CSV_control_units_verified":True}
    (root / "verified.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print("S03 browser, bindings, observations, cutoff state, CSV control conversion and independent future replay passed")


if __name__ == "__main__":
    main()
