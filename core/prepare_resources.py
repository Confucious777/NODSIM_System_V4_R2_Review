"""Recreate the three authenticated, aligned input windows from the audited local cache.

Usage: python -m core.prepare_resources --cache <read-only cache directory>
Only core_resources is written. Installed workers read the generated data directly.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "core_resources"
KEYS = "DFCVPMIR"
NAMES = dict(
    zip(
        KEYS,
        (
            "大尺度断裂",
            "裂缝识别-final",
            "洞穴识别",
            "孔洞",
            "孔隙度-final",
            "各向异性反演微裂缝",
            "波阻抗",
            "叠前反演VpVs",
        ),
    )
)
WINDOWS = {
    "central": ((368, 432), (450, 530), (100, 164)),
    "cave_peak": ((163, 227), (888, 971), (155, 219)),
    "fault_track": ((392, 456), (480, 560), (188, 252)),
}
# Frozen sorted-eight-source identity from V1.3 04_candidates/*/config.json.
SOURCE_GROUP = "1863c23e6d5ea5bcbef7dfb0ac1b4c432437f0f09f4d96d431044f024bfc4a91"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    cache = parser.parse_args().cache.resolve(strict=True)
    catalog = json.loads((cache / "索引.json").read_text(encoding="utf-8"))["cubes"]
    sources = {key: catalog[name] for key, name in NAMES.items()}
    group = "".join(sources[k]["source_sha256"] for k in sorted(sources))
    if hashlib.sha256(group.encode()).hexdigest() != SOURCE_GROUP:
        raise ValueError("Original SEG-Y source identities differ from the frozen V1.3 configuration")
    data = {}
    for key, source in sources.items():
        path = (cache / source["array"]).resolve(strict=True)
        if not path.is_relative_to(cache):
            raise ValueError("Cache array outside declared cache directory")
        cube = np.load(path, mmap_mode="r", allow_pickle=False)
        if (
            list(cube.shape) != source["shape"]
            or cube.dtype.str != source["dtype"]
            or source["verified_samples"] != cube.size
        ):
            raise ValueError(f"Cache metadata mismatch for {key}")
        shift = (-1, 10, 4) if key == "D" else (0, 0, 0)
        for roi, bounds in WINDOWS.items():
            indices = tuple(slice(a + s, b + s) for (a, b), s in zip(bounds, shift))
            data[f"{roi}_{key}"] = np.array(cube[indices], order="C", copy=True)
    directory = RESOURCES
    directory.mkdir(exist_ok=True)
    target = directory / "aligned_rois.npz"
    with (directory / "aligned_rois.partial").open("wb") as stream:
        np.savez_compressed(stream, **data)
    (directory / "aligned_rois.partial").replace(target)
    detail = {
        "axis_order": ["IL", "XL", "k"],
        "coordinate_domain": "native_index",
        "bounds": "zero-based half-open offsets on reference array with native origin [500,610,0]",
        "reference_origin": [500, 610, 0],
        "windows": WINDOWS,
        "D_native_offset": [-1, 10, 4],
        "combined_source_sha256": SOURCE_GROUP,
        "cubes": {
            k: {
                f: v[f]
                for f in (
                    "name",
                    "source_sha256",
                    "shape",
                    "dtype",
                    "array_data_sha256",
                    "verified_samples",
                )
            }
            for k, v in sources.items()
        },
        "array_sha256": {k: hashlib.sha256(v.tobytes(order="C")).hexdigest() for k, v in data.items()},
        "packed_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
    }
    (directory / "aligned_rois.json").write_text(
        json.dumps(detail, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(target.name, target.stat().st_size, detail["packed_sha256"])


if __name__ == "__main__":
    main()
