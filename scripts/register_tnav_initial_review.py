"""Register an audited engineering initial-state projection as a new review revision."""

import argparse
import json
from pathlib import Path
import shutil

from core.io import sha256
from server.field_review import APPROVED_FILES, register
from server.store import DEFAULT_STATE, ROOT, Store, safe_relative


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, default=DEFAULT_STATE)
    p.add_argument("--project", default="yingmai")
    p.add_argument("--prior", type=Path, default=ROOT / "evidence/s04-ab/candidate-final")
    p.add_argument("--mapping", type=Path, default=ROOT / "evidence/s04-ab/tn-initial-mapping-final")
    p.add_argument("--output", type=Path, default=ROOT / "evidence/s04-ab/tn-initial-review")
    args = p.parse_args()
    document = json.loads((args.prior/"field_preparation.json").read_text("utf8"))
    summary = json.loads((args.mapping/"mapping_review.json").read_text("utf8"))
    assert summary["nodes_with_overlap"] + len(summary["nodes_without_overlap"]) == document["metrics"]["nodes"]
    args.output.mkdir(parents=True, exist_ok=True)
    prior_files = set(APPROVED_FILES.values()) | set(document["provenance"])
    for name in sorted(prior_files - {"field_preparation.json"}):
        shutil.copyfile(safe_relative(args.prior.resolve(), name), safe_relative(args.output.resolve(), name))
    for name in ("node_initial_state.csv", "mapping_review.json", "completion_comparison.csv", "component_coverage.csv",
                 "nominal_vertical_sensitivity.csv"):
        shutil.copyfile(args.mapping/name, args.output/name)
        document["provenance"][name] = sha256(args.output/name)
    reading = document["field_evidence"]["pvt_relperm_and_initial_state"]
    reading["source"] = "node_initial_state.csv; mapping_review.json; field_constitutive_candidate.json"
    reading["reason"] = (f"tN 起算帧已映射 {summary['nodes_with_overlap']} 个节点。"
                         f"{len(summary['nodes_without_overlap'])} 个节点缺少重叠初态，节点相渗分区仍待核实。")
    for phase in ("forward", "history"):
        for blocker in document[phase]["blockers"]:
            if blocker["code"] == "pvt_relperm_and_initial_state":
                blocker["reason"] = reading["reason"]
    document["tn_initial_projection"] = summary
    (args.output/"field_preparation.json").write_text(json.dumps(document,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    model = register(Store(args.workspace), args.project, args.output)
    print(model["id"])


if __name__ == "__main__":
    main()
