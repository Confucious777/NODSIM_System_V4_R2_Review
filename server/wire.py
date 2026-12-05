"""NDG1: padded UTF-8 metadata plus aligned little-endian arrays for WebGL uploads."""

import json
import struct
import numpy as np

MIME = "application/vnd.nodsim.geometry"


def encode_scene(scene):
    header = {k: v for k, v in scene.items() if k != "layers"}
    payload = bytearray()
    layers = []
    for layer in scene["layers"]:
        record = dict(layer)
        wire = {}
        for key in ("xyz", "colors", "ids"):
            if key not in record or record[key] is None:
                continue
            values = np.asarray(record[key])
            if key == "ids" and values.dtype.kind not in "iu":
                continue
            dtype = "<i4" if key == "ids" else "<f4"
            if (
                key == "ids"
                and values.size
                and (values.max() > 2**31 - 1 or values.min() < -(2**31))
            ):
                continue
            array = np.ascontiguousarray(values, dtype=dtype).ravel()
            wire[key] = {
                "offset": len(payload),
                "length": int(array.size),
                "type": "i32" if key == "ids" else "f32",
            }
            payload += array.tobytes()
            del record[key]
        record["_arrays"] = wire
        layers.append(record)
    header["layers"] = layers
    blob = json.dumps(
        header, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")
    padding = bytes((-len(blob)) % 4)
    return b"NDG1" + struct.pack("<I", len(blob)) + blob + padding + payload
