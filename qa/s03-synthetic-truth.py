"""Generate labeled synthetic observations on the browser case's edited network."""
import argparse
import json
from pathlib import Path

from nodsim_core.network import load
from nodsim_history.observations import production_average
from nodsim_solver import simulate


def main():
    p = argparse.ArgumentParser()
    p.add_argument("published", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    source = args.published
    data = load(source / "solver_network.json")
    parameters = json.loads((source / "parameters_input.json").read_text("utf8"))
    plan = json.loads((source / "schedule_input.json").read_text("utf8"))
    opts = json.loads((source / "solver_axes.json").read_text("utf8"))["options"]
    name = next(w for w, setting in plan["events"][0]["wells"].items() if setting["mode"] == "produce_bhp")
    node = sorted({c["node"] for c in data["completions"] if c["well"] == name})[0]
    parameters["multipliers"] = {"PV": {str(node): 1.35}}
    truth = simulate(data, parameters, plan, opts)
    assert truth["status"] == "success", truth.get("reason")
    assert plan["end_day"] == 12
    rows = []
    for i, day in enumerate(truth["day"]):
        if day > 0 and day % 2 == 0:
            rows.append(dict(kind="pressure", location=str(node), day=float(day), unit="MPa",
                             value=float(truth["pressure"][i, node]), sigma=.012))
            for index, phase in enumerate(("water", "oil", "gas")):
                well_index = truth["well_names"].index(name)
                value = production_average(truth["day"], truth["well_rate"][:, well_index, index], day-2.0, day)
                rows.append(dict(kind=phase+"_rate", location=name, day=float(day), start_day=float(day-2.0),
                                 unit="sm3/d", value=value, sigma=max(.001, .025 * value)))
    assert len(rows) == 24, rows
    args.output.write_text(json.dumps({"observations":rows,"groups":[dict(name="节点 PV",kind="PV",ids=[str(node)],
        lower=.5, upper=2.2, log_std=.28)], "truth_multiplier":1.35,"well":name}, ensure_ascii=False, indent=2), "utf8")


if __name__ == "__main__":
    main()
