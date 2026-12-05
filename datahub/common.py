"""Fixed source locations and shared data conventions."""

from pathlib import Path
import csv
import io
import json
import math
import os
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "datasets" / "datahub-v1"
HANDOFF = ROOT / "handoff"
ARCHIVES = {
    "legacy": "Seismic_NODSIM_V1.3_英买完整图件_轻量查看包.zip",
    "increment": "英买_地震NODSIM_模型改进_20261202.zip",
    "audit": "英买2_交给GPT_八个原始地震体.zip",
    "survey": "英买2_原始地震体补充调查_交给GPT.zip",
    "guide": "产能预测系统图文指南.zip",
}
KEYS = "DFCVPMIR"
ROIS = ("central", "fault_track", "cave_peak")
MODELS = tuple(f"{r}__{v}" for r in ("full", *ROIS) for v in ("baseline", "block16"))
NAMES = ("unassigned", "C", "F", "M_v", "M_matrix")
COLORS = {
    "C": "#00A087",
    "F": "#D9854F",
    "M_v": "#4C9BC4",
    "M_matrix": "#9D907C",
    "flow": "#C18B5B",
    "exchange": "#5C9BB8",
    "face": "#E64B35",
    "unassigned": "#A8B5BF",
    "W": "#3C5488",
}
REFERENCE = np.array([500, 610, 0])
AXES = ("inline", "crossline", "horizontal")
# Matrix axis order in the delivered 2D numeric planes.
PLANE_AXES = ((2, 1), (2, 0), (0, 1))
MAX_RANGE = 8 * 1024**2


def archive_path(group):
    return HANDOFF / "07_原始交接资料" / ARCHIVES[group]


def prefix(model):
    if model not in MODELS:
        raise ValueError("Unknown model namespace")
    return "03_static_network/" if model == "full__block16" else f"04_candidates/{model}/"


def checked(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value, name, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} requires an integer from {low} to {high}") from None
    checked(low <= number <= high, f"{name} outside [{low}, {high}]")
    return number


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf8", suffix=".part", dir=path.parent, delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def scalar(v):
    if not isinstance(v, str):
        return v
    if not v.strip():
        return None
    if v in ("True", "False"):
        return v == "True"
    try:
        return int(v)
    except ValueError:
        try:
            x = float(v)
            return x if math.isfinite(x) else None
        except ValueError:
            return v


def table(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    return {
        "columns": reader.fieldnames,
        "rows": [{k: scalar(v) for k, v in row.items()} for row in reader],
    }


def sample_indices(size, limit):
    if limit <= 0 or size == 0:
        return np.empty(0, dtype=np.intp)
    if size <= limit:
        return np.arange(size, dtype=np.intp)
    if limit == 1:
        return np.array([size // 2], dtype=np.intp)
    return np.linspace(0, size - 1, limit).round().astype(np.intp)
