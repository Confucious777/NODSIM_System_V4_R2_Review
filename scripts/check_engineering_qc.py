"""Exercise all ten CSV contracts using explicitly synthetic field-format examples."""

import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.qc import SCHEMAS, validate_csv

samples = {
    "trajectory": "T,1,1,2,3",
    "completion": "T,1,3",
    "production": "T,2026-01-01,0,,3",
    "injection": "T,2026-01-01,0",
    "pvt": "10,1.08,3",
    "relperm": "0.4,0.2,0.7",
    "schedule": "T,2026-01-01,rate,0",
    "observation": "T,2026-01-01,",
    "registration": "500,610,100,200",
    "initial_state": "1,10,0.3,0.1",
}
out = []
for role, (fields, units) in SCHEMAS.items():
    data = fields.replace(" ", ",") + "\n" + samples[role] + "\n"
    record = validate_csv(role, units[0], data)
    try:
        validate_csv(role, "invalid-unit", data)
    except ValueError:
        record["invalid_unit_rejected"] = True
    else:
        raise AssertionError(role)
    out.append(record)
(ROOT / "evidence/工程表QC.json").write_text(
    json.dumps(
        {"data_kind": "synthetic_schema_test", "results": out},
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf8",
)
print("validated engineering schemas", len(out))
