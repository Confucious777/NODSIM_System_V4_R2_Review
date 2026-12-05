"""Register a verified S04-AB review bundle into an existing local workspace."""
import argparse
from pathlib import Path

from server.field_review import register
from server.store import DEFAULT_STATE, ROOT, Store

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--workspace", type=Path, default=DEFAULT_STATE)
p.add_argument("--source", type=Path, default=ROOT / "evidence/s04-ab/candidate-final")
p.add_argument("--project", default="yingmai")
a = p.parse_args()
print(register(Store(a.workspace), a.project, a.source)["id"])
