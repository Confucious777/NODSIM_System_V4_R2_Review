"""Bounded native-coordinate reads of fixed planes, verified NPY cubes and IBM SEG-Y."""

from copy import deepcopy
from functools import lru_cache
import math
import struct

import numpy as np

from .common import AXES, PLANE_AXES, checked, integer, sample_indices
from .store import mapped, read_json


@lru_cache(maxsize=12)
def segy_words(path, shape):
    with path.open("rb") as f:
        h = f.read(3600)
    checked(
        len(h) == 3600
        and struct.unpack_from(">H", h, 3224)[0] == 1
        and struct.unpack_from(">HHh", h, 3500) == (0x100, 1, 0)
        and struct.unpack_from(">H", h, 3220)[0] == shape[2],
        "Unsupported native SEG-Y trace layout",
    )
    checked(
        path.stat().st_size == 3600 + shape[0] * shape[1] * (240 + 4 * shape[2]),
        "SEG-Y trace grid size mismatch",
    )
    records = np.memmap(
        path, mode="r", dtype=">u4", offset=3600, shape=(shape[0], shape[1], 60 + shape[2])
    )
    return records[:, :, 60:]


def ibm(words):
    mantissa = (words & 0x00FFFFFF).astype(np.float64)
    exponent = ((words >> 24) & 127).astype(np.int32)
    return np.copysign(
        np.ldexp(mantissa, 4 * (exponent - 64) - 24), np.where(words >> 31, -1.0, 1.0)
    )


def attribute(db, q):
    key = q.get("attr", "F")
    checked(key in db.attrs, "Unknown seismic attribute")
    return db.attrs[key]


def raw_native(db, a, coords, backend="auto"):
    key = a["id"]
    for tag in ("cache", "segy"):
        sid = tag + "/" + key
        if backend not in ("auto", tag) or not db.present(sid):
            continue
        path = db.disk(sid)
        shape = tuple(a["shape"])
        if tag == "cache":
            arr = mapped(path)
            checked(
                arr.shape == shape and arr.dtype.str == a["cache_dtype"],
                "Cache/native grid mismatch",
            )
            values = np.asarray(arr[coords])
        else:
            values = ibm(segy_words(path, shape)[coords])
        db.disk(sid)
        return values, sid
    raise ValueError(f"No verified {backend} native volume for {key} at this location")


def histogram(db, q):
    a = attribute(db, q)
    return {
        "attr": a["id"],
        "bins": deepcopy(read_json(db.path / a["id"] / "hist.json")),
        "stats": dict(a["stats"]),
        "counts": dict(a["counts"]),
        "domain": "native_index",
        "sample_total": a["metadata"]["sample_total"],
        "source": a["hist_source"],
        "attribute_unit": None,
    }


def plane(db, q):
    a = attribute(db, q)
    axis = q.get("axis", "horizontal")
    checked(axis in AXES, "Unknown section axis")
    dim = AXES.index(axis)
    rd, cd = PLANE_AXES[dim]
    origin = a["origin"]
    size = a["shape"]
    fixed = a["fixed"][axis]
    index = integer(q.get("index", fixed), "index", origin[dim], origin[dim] + size[dim] - 1)

    def positions(d, label, default):
        lo = integer(q.get(label + "0", origin[d]), label + "0", origin[d], origin[d] + size[d] - 1)
        hi = integer(
            q.get(label + "1", origin[d] + size[d] - 1), label + "1", lo, origin[d] + size[d] - 1
        )
        count = integer(q.get(label + "s", default), label + "s", 1, 256)
        values = lo + sample_indices(hi - lo + 1, count)
        if label + '_pin' not in q:
            return values
        requested = integer(q[label + '_pin'], label + '_pin', lo, hi)
        if requested not in values:
            # Keep both extents in the normal decimated section while including the exact pick.
            candidates = np.arange(1, len(values) - 1) if len(values) > 2 else np.arange(len(values))
            replace_at = candidates[np.argmin(np.abs(values[candidates] - requested))]
            values[replace_at] = requested
            values.sort()
        return values

    rows = positions(rd, "row", 48)
    cols = positions(cd, "col", 72)
    backend = q.get("source", "auto")
    checked(backend in ("auto", "fixed", "cache", "segy"), "Unknown seismic source")
    if index == fixed and backend in ("auto", "fixed"):
        data = db.array(a["id"], axis)[np.ix_(rows - origin[rd], cols - origin[cd])]
        sid = a["source"]
    else:
        checked(backend != "fixed", "Only the documented fixed section exists in this archive")
        coords = [None] * 3
        coords[dim] = index - origin[dim]
        coords[rd] = rows[:, None] - origin[rd]
        coords[cd] = cols[None, :] - origin[cd]
        data, sid = raw_native(db, a, tuple(coords), backend)
    # The audited arrays preserve finite suspect microfracture samples, including values beyond float32.
    checked(np.isfinite(data).all(), "Unexpected nonfinite raw slice in verified source")
    return {
        "attr": a["id"],
        "axis": axis,
        "index": index,
        "fixed": index == fixed,
        "source": sid,
        "domain": "native_index",
        "row_axis": ("IL", "XL", "k")[rd],
        "col_axis": ("IL", "XL", "k")[cd],
        "rows": rows.tolist(),
        "cols": cols.tolist(),
        "shape": [size[rd], size[cd]],
        "sample_shape": list(data.shape),
        "values": data.tolist(),
        "display_range": list(a["range"]),
        "suspect_rule": "raw < 0" if a["id"] == "M" else None,
        "attribute_unit": None,
    }


def point(db, q):
    a = attribute(db, q)
    origin = a["origin"]
    size = a["shape"]
    loc = [
        integer(q.get(name), name, o, o + n - 1)
        for name, o, n in zip(("il", "xl", "k"), origin, size)
    ]
    pos = tuple(v - o for v, o in zip(loc, origin))
    backend = q.get("source", "auto")
    checked(backend in ("auto", "fixed", "cache", "segy"), "Unknown seismic source")
    if backend in ("fixed", "auto"):
        for d, axis in enumerate(AXES):
            if loc[d] == a["fixed"][axis]:
                rd, cd = PLANE_AXES[d]
                value = float(db.array(a["id"], axis)[pos[rd], pos[cd]])
                sid = a["source"]
                break
        else:
            checked(backend != "fixed", "Point is outside all three fixed planes")
            value, sid = raw_native(db, a, pos)
    else:
        value, sid = raw_native(db, a, pos, backend)
    value = float(value)
    finite = math.isfinite(value)
    return {
        "attr": a["id"],
        "il": loc[0],
        "xl": loc[1],
        "k": loc[2],
        "value": value if finite else None,
        "qc": (
            "missing"
            if not finite
            else "suspect_negative" if a["id"] == "M" and value < 0 else "valid"
        ),
        "source": sid,
        "native_sha256": a["native_sha256"],
        "domain": "native_index",
        "attribute_unit": None,
    }


def at_reference(db, key, locations, model=None):
    """Gather real values on the seven-cube reference grid, applying the delivered D registration."""
    a = db.attrs[key]
    locations = np.asarray(locations, dtype="i4").reshape(-1, 3)
    if model is not None and model["roi"] != "full":
        group = "roi-evidence/" + model["roi"]
        p = db.path / group / (key + ".npy")
        if p.is_file():
            ix = locations - np.array(model["origin"])
            values = db.array(group, key)[tuple(ix.T)]
            return (
                values.astype("f8"),
                read_json(db.path / "roi-evidence" / "sources.json")[model["roi"]][key],
            )
    indices = locations - np.array(a["origin"])
    indices[:, 2] += 4 if key == "D" else 0
    inside = np.all((indices >= 0) & (indices < np.array(a["shape"])), axis=1)
    values = np.full(len(indices), np.nan)
    if not any(db.present(s) for s in a["native_sources"]):
        return values, None
    sampled, sid = raw_native(db, a, tuple(indices[inside].T))
    values[inside] = sampled
    return values, sid



def preview_volume(db, q):
    """Produce a bounded, native-coordinate 3D sample from a registered attribute volume."""
    a = attribute(db, q)
    origin = np.asarray(a["origin"], dtype="i4")
    shape = np.asarray(a["shape"], dtype="i4")
    lo = float(q.get("min", a["range"][0]))
    hi = float(q.get("max", a["range"][1]))
    checked(np.isfinite([lo, hi]).all() and lo < hi, "Invalid display threshold")
    coords = np.meshgrid(*(sample_indices(n, limit) for n, limit in zip(shape, (36, 36, 20))), indexing="ij")
    coords = np.stack(coords, axis=-1).reshape(-1, 3)
    values, source = raw_native(db, a, tuple(coords.T))
    mask = np.isfinite(values) & (values >= lo) & (values <= hi)
    if a["id"] in ("M", "R"):
        mask &= values >= 0 if a["id"] == "M" else values != 0
    if q.get("mode") == "grid":
        samples = np.asarray(values, dtype="f8").copy()
        missing = ~np.isfinite(samples)
        if a["id"] == "M":
            missing |= samples < 0
        if a["id"] == "R":
            missing |= samples == 0
        samples[missing] = np.nextafter(lo, -np.inf)
        return {"source": source, "id": a["id"], "range": [lo, hi], "domain": "native_index",
                "values": samples.tolist(), "positions": (coords + origin).tolist(), "missing_count": int(missing.sum()),
                "candidate_count": len(coords), "in_range_count": int(mask.sum()), "source_sha256": a["native_sha256"]}
    kept = np.flatnonzero(mask)
    kept = kept[sample_indices(len(kept), min(8000, len(kept)))] if len(kept) else kept
    positions = coords[kept] + origin
    return {"source": source, "id": a["id"], "range": [lo, hi], "domain": "native_index",
            "values": values[kept].astype(float).tolist(), "positions": positions.tolist(),
            "candidate_count": len(coords), "in_range_count": int(mask.sum()), "source_sha256": a["native_sha256"]}
