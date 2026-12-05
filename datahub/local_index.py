"""Index each ROI's observed interfaces and keep small coordinate-registered numeric crops."""

from pathlib import Path
import tempfile

import numpy as np

from .common import KEYS, ROIS, atomic_json, checked
from .seismic import ibm, segy_words
from .store import Store, mapped


def make_crops(db, roi, dest):
    m = db.model(roi + "__block16")
    shape = np.array(m["shape"])
    origin = np.array(m["origin"])
    result = {}
    for key, a in db.attrs.items():
        sources = [sid for sid in a["native_sources"] if db.present(sid)]
        if not sources:
            continue
        sid = sources[0]
        path = db.disk(sid)
        start = origin - a["origin"]
        start[2] += 4 if key == "D" else 0
        checked(
            (start >= 0).all() and (start + shape <= a["shape"]).all(), "ROI exceeds audited cube"
        )
        ix = tuple(slice(int(i), int(i + n)) for i, n in zip(start, shape))
        if sid.startswith("cache/"):
            arr = mapped(path)[ix]
        else:
            arr = ibm(segy_words(path, tuple(a["shape"]))[ix]).astype(a["cache_dtype"])
        checked(np.isfinite(arr).all(), "Nonfinite source ROI crop")
        np.save(dest / (key + ".npy"), arr, allow_pickle=False)
        result[key] = sid
    return result


def index_contacts(db, model, crops, sources, dest):
    m = db.model(model)
    E = db.array(model, "edges")
    L = db.array(model, "labels")
    n = m["counts"]["nodes"] + 1
    code = E[:, 0].astype("i8") * n + E[:, 1]
    order = np.argsort(code)
    keys = code[order]
    edge_list = []
    packed = []
    for axis in range(3):
        lo = [slice(None)] * 3
        hi = lo.copy()
        lo[axis] = slice(None, -1)
        hi[axis] = slice(1, None)
        left = L[tuple(lo)]
        right = L[tuple(hi)]
        pos = np.nonzero((left > 0) & (right > 0) & (left != right))
        a = left[pos]
        b = right[pos]
        match = np.minimum(a, b).astype("i8") * n + np.maximum(a, b)
        idx = np.searchsorted(keys, match)
        checked(
            np.all(idx < len(keys)) and np.array_equal(keys[idx], match),
            "Unregistered local label pair",
        )
        rows = order[idx]
        checked(
            np.array_equal(np.bincount(rows, minlength=len(E)), E[:, 2 + axis]),
            "Local interface/edge directions disagree: " + model,
        )
        edge_list.append(rows)
        packed.append((np.ravel_multi_index(pos, L.shape) * 6 + axis * 2 + (a > b)).astype("u4"))
    rows = np.concatenate(edge_list)
    order = np.argsort(rows, kind="stable")
    words = np.concatenate(packed)[order]
    rows = rows[order]
    ptr = np.r_[0, np.bincount(rows, minlength=len(E)).cumsum()].astype("i4")
    np.save(dest / "face_words.npy", words)
    np.save(dest / "face_ptr.npy", ptr)
    lower = np.column_stack(np.unravel_index(words // 6, L.shape))
    axis = (words % 6) // 2
    flip = (words % 2).astype(bool)
    upper = lower + np.eye(3, dtype="i4")[axis]
    src = np.where(flip[:, None], upper, lower)
    dst = np.where(flip[:, None], lower, upper)
    sums = np.zeros((8, len(E), 2))
    counts = np.zeros(sums.shape, "i4")
    suspect = np.zeros_like(counts)
    for j, key in enumerate(KEYS):
        if key not in sources:
            continue
        # Do not keep stage files memory-mapped across the atomic directory rename on Windows.
        values = np.load(crops / (key + ".npy"), allow_pickle=False)
        for side, locations in enumerate((src, dst)):
            v = values[tuple(locations.T)]
            bad = (v < 0) if key == "M" else np.zeros(len(rows), bool)
            ok = np.isfinite(v) & ~bad
            sums[j, :, side] = np.bincount(rows[ok], weights=v[ok], minlength=len(E))
            counts[j, :, side] = np.bincount(rows[ok], minlength=len(E))
            suspect[j, :, side] = np.bincount(rows[bad], minlength=len(E))
    centers = db.array(model, "xyz")[:, [1, 0, 2]] - m["origin"]
    mid = lower[np.arange(len(axis)), axis] + 0.5
    dist = np.maximum(0.5, np.abs(centers[E[rows, 0] - 1, axis] - mid)) + np.maximum(
        0.5, np.abs(centers[E[rows, 1] - 1, axis] - mid)
    )
    np.save(dest / "g.npy", np.bincount(rows, weights=1 / dist, minlength=len(E)))
    for key, val in (("raw_sum", sums), ("valid_count", counts), ("suspect_count", suspect)):
        np.save(dest / (key + ".npy"), val)
    return len(words)


def ensure_local_index(generation):
    target = generation / "roi-evidence"
    if (target / "sources.json").is_file():
        return
    db = Store(generation)
    with tempfile.TemporaryDirectory(prefix="roi-build-", dir=generation.parent) as tmp:
        stage = Path(tmp) / "index"
        stage.mkdir()
        meta = {}
        for roi in ROIS:
            d = stage / roi
            d.mkdir()
            sources = make_crops(db, roi, d)
            meta[roi] = sources
            for variant in ("baseline", "block16"):
                model = roi + "__" + variant
                dest = stage / model
                dest.mkdir()
                index_contacts(db, model, d, sources, dest)
        atomic_json(stage / "sources.json", meta)
        try:
            stage.rename(target)
        except OSError:
            if not (target / "sources.json").is_file():
                raise
