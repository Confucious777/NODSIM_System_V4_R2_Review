"""Package the Windows runtime and its locked local distributions for offline delivery."""

import argparse
import importlib.metadata as md
import json
from pathlib import Path
import shutil
import sys
import sysconfig
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def freeze(roots):
    seen = {}
    todo = list(roots)
    while todo:
        name = todo.pop()
        key = canonicalize_name(name)
        if key in seen:
            continue
        dist = md.distribution(name)
        seen[key] = dist
        for entry in dist.requires or []:
            req = Requirement(entry)
            if req.marker is None or req.marker.evaluate({"extra": ""}):
                todo.append(req.name)
    return seen


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--dest", type=Path, default=ROOT / "runtime")
    a.add_argument("--extra", nargs="*", default=[])
    args = a.parse_args()
    dst = args.dest.resolve()
    dst.mkdir(parents=True, exist_ok=True)
    base = Path(sys.base_prefix)
    pages = Path(sysconfig.get_path("purelib")).resolve()
    pending = freeze(
        [
            "numpy",
            "scipy",
            "jsonschema",
            "psutil",
            "pandas",
            "matplotlib",
            "h5py",
            "networkx",
            "pillow",
            "threadpoolctl",
            *args.extra,
        ]
    )
    target = dst / "Lib/site-packages"
    target.mkdir(parents=True, exist_ok=True)
    for mask in (
        "python.exe",
        "pythonw.exe",
        "python*.dll",
        "vcruntime*.dll",
        "LICENSE.txt",
    ):
        for f in base.glob(mask):
            shutil.copy2(f, dst / f.name)
    shutil.copytree(base / "DLLs", dst / "DLLs", dirs_exist_ok=True)
    shutil.copytree(
        base / "Lib",
        dst / "Lib",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            "site-packages",
            "__pycache__",
            "test",
            "tests",
            "idlelib",
            "ensurepip",
            "tkinter",
            "turtledemo",
            "venv",
        ),
    )
    for name, dist in sorted(pending.items()):
        for rel in dist.files or []:
            src = Path(dist.locate_file(rel)).resolve()
            if not src.is_relative_to(pages) or not src.is_file():
                continue
            rel = src.relative_to(pages)
            if "__pycache__" in rel.parts or src.suffix == ".pyc":
                continue
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    (dst / "python311._pth").write_text(
        ".\nDLLs\nLib\nLib/site-packages\n..\nimport site\n", encoding="ascii"
    )
    lock = (
        "\n".join(f"{name}=={dist.version}" for name, dist in sorted(pending.items()))
        + "\n"
    )
    (ROOT / "requirements.lock.txt").write_text(lock, encoding="utf-8")
    print(
        "runtime:",
        dst,
        "Python:",
        sys.version.split()[0],
        "distributions:",
        len(pending),
        flush=True,
    )


if __name__ == "__main__":
    main()
