"""Build the Windows archive from an explicit allowlist; no live instance or transient credentials."""

import argparse, hashlib, json, os, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "NODSIM_System_V2.0"
PARTS = (
    "server",
    "worker",
    "datahub",
    "core",
    "core_resources",
    "datasets",
    "web",
    "scripts",
    "tests",
    "qa",
    "docs",
    "handoff",
    "handoff_v2",
    "runtime",
    "examples",
)
TOP = (
    "启动平台.cmd",
    "停止平台.cmd",
    "环境检查.cmd",
    "README.md",
    "requirements.lock.txt",
)


def files():
    for component in PARTS:
        base = ROOT / component
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if (
                not f.is_file()
                or f.suffix in (".pyc", ".tmp")
                or "__pycache__" in f.parts
            ):
                continue
            if (
                component == "core"
                and ("replayed-final" in f.parts or "replayed-smoke" in f.parts)
                and f.name != "smoke_summary.json"
            ):
                continue
            yield f
    for n in TOP:
        if (ROOT / n).is_file():
            yield ROOT / n
    for p in (ROOT / "evidence").rglob("*"):
        if (
            p.is_file()
            and ("browser" not in p.relative_to(ROOT / "evidence").parts)
            and p.name not in ("server.err.log", "server.out.log")
            and p.suffix not in (".pyc", ".tmp")
        ):
            yield p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dest", type=Path)
    args = ap.parse_args()
    dest = args.dest.resolve()
    dest.parent.mkdir(exist_ok=True, parents=True)
    tmp = dest.with_suffix(".partial")
    seen = {}
    count = 0
    with zipfile.ZipFile(
        tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True
    ) as z:
        for p in files():
            rel = p.relative_to(ROOT).as_posix()
            count += 1
            with p.open("rb") as f:
                sha = hashlib.file_digest(f, "sha256").hexdigest()
            seen[rel] = {"sha256": sha, "bytes": p.stat().st_size}
            z.write(p, PREFIX + "/" + rel)
        z.writestr(
            PREFIX + "/release-manifest.json",
            json.dumps(seen, ensure_ascii=False, separators=(",", ":")),
        )
    with zipfile.ZipFile(tmp) as z:
        bad = z.testzip()
        if bad:
            raise ValueError("CRC error: " + bad)
    os.replace(tmp, dest)
    with dest.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    dest.with_suffix(".sha256").write_text(
        sha + "  " + dest.name + "\n", encoding="utf-8"
    )
    print(
        "Package",
        dest,
        "files",
        count,
        "bytes",
        dest.stat().st_size,
        "sha256",
        sha,
        flush=True,
    )


if __name__ == "__main__":
    main()
