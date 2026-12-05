"""Read-only worker for the sole runnable V2 workflow engine."""

import hashlib
import json
import sys
from pathlib import Path

from server.qc import validate_csv
from server.store import Fault, dumps
from server.workflow_v2_contract import MAX_CSV, asset_path, require


def inspect(base, payload):
    sources = []
    for pin in payload["snapshot"]["sources"]:
        path = asset_path(base, pin)
        try:
            with path.open("rb") as stream:
                if pin["format"] == "csv":
                    raw = stream.read(MAX_CSV + 1)
                    size = len(raw)
                    digest = hashlib.sha256(raw).hexdigest()
                else:
                    hasher = hashlib.sha256()
                    size = 0
                    while chunk := stream.read(1024**2):
                        size += len(chunk)
                        require(
                            size <= pin["size_bytes"],
                            "ASSET_SIZE",
                            "资产字节数已改变",
                            409,
                        )
                        hasher.update(chunk)
                    digest = hasher.hexdigest()
        except OSError as exc:
            raise Fault(
                409, "ASSET_UNAVAILABLE", f"无法读取登记资产 {pin['asset_id']}"
            ) from exc
        require(size == pin["size_bytes"], "ASSET_SIZE", "资产字节数已改变", 409)
        require(digest == pin["sha256"], "ASSET_HASH", "资产内容与固定摘要不符", 409)
        check = {"status": "verified", "validation": "registered_manifest_sha256"}
        if pin["format"] == "csv":
            try:
                check = validate_csv(pin["role"], pin["unit"], raw.decode("utf-8-sig"))
            except (ValueError, TypeError) as exc:
                raise Fault(422, "TABLE_QC", str(exc)[:300]) from exc
        fields = (
            "asset_id",
            "role",
            "data_kind",
            "unit",
            "format",
            "storage",
            "size_bytes",
            "sha256",
            "catalog_sha256",
        )
        sources.append({**{k: pin[k] for k in fields}, "qc": check})
    return sources


def main():
    try:
        payload = json.load(sys.stdin.buffer)
        result = {"sources": inspect(Path(sys.argv[1]), payload)}
    except Fault as exc:
        result = {"error": {"code": exc.code, "reason": str(exc)}}
    sys.stdout.buffer.write(dumps(result).encode("utf-8"))


if __name__ == "__main__":
    main()
