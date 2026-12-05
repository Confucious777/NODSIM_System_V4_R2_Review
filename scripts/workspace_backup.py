"""Offline workspace backup and atomic restore to a fresh directory."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import os
import shutil
import sqlite3
import stat
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "platform.sqlite3"
DATA_DIRS = ("blobs", "runs", "model-edits", "workflow-v2-results", "field-review")
MANIFEST = "backup-manifest.json"
LIMIT = 16 * 1024**3


def data_name(name):
    p = PurePosixPath(name)
    if (
        not name
        or ":" in name
        or "\\" in name
        or ".." in p.parts
        or p.is_absolute()
        or p.as_posix() != name
    ):
        raise ValueError(f"无效的归档路径 {name}")
    if name != DATABASE and (len(p.parts) < 2 or p.parts[0] not in DATA_DIRS):
        raise ValueError(f"未登记的归档内容 {name}")
    return p


def file_record(path):
    with path.open("rb") as f:
        return {
            "bytes": path.stat().st_size,
            "sha256": hashlib.file_digest(f, "sha256").hexdigest(),
        }


def check_database(path):
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if (
            con.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or con.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("工作区数据库完整性或外键检查失败")
        con.execute("SELECT id FROM projects LIMIT 1").fetchone()
    finally:
        con.close()


def archive_workspace(workspace, destination):
    workspace = workspace.resolve(strict=True)
    destination = destination.resolve()
    if (workspace / "instance.json").exists():
        raise ValueError("关闭工作台后再备份此目录")
    if not (workspace / DATABASE).is_file() or destination.exists():
        raise ValueError("工作区数据库缺失或目标文件已存在")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".nodsim-backup-", dir=destination.parent
    ) as temp:
        temp = Path(temp)
        db = temp / DATABASE
        source = sqlite3.connect((workspace / DATABASE).as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(db)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        check_database(db)
        members = {DATABASE: db}
        for top in DATA_DIRS:
            for f in (workspace / top).rglob("*"):
                if f.is_file():
                    if f.is_symlink() or f.resolve() != f:
                        raise ValueError("归档路径指向其他位置")
                    key = f.relative_to(workspace).as_posix()
                    data_name(key)
                    members[key] = f
        records = {name: file_record(f) for name, f in members.items()}
        if len(records) > 30000 or sum(x["bytes"] for x in records.values()) > LIMIT:
            raise ValueError("工作区超过单包容量")
        archive = temp / "workspace.zip"
        with zipfile.ZipFile(
            archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3
        ) as z:
            z.writestr(
                MANIFEST,
                json.dumps(
                    {"schema_version": "2.0-workspace-backup", "files": records},
                    ensure_ascii=False,
                ),
            )
            for name, f in members.items():
                z.write(f, name)
        os.rename(archive, destination)
    return len(records)


def restore_workspace(archive, destination):
    destination = destination.resolve()
    if destination.exists():
        raise ValueError("请为还原选择一个新工作区目录")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".nodsim-restore-", dir=destination.parent
    ) as temp:
        out = Path(temp) / "restored"
        out.mkdir()
        with zipfile.ZipFile(archive) as z:
            members = z.infolist()
            names = [x.filename for x in members]
            if (
                len(names) != len(set(x.casefold() for x in names))
                or len(names) > 30001
                or sum(x.file_size for x in members) > LIMIT
            ):
                raise ValueError("归档存在重复路径或超过容量")
            if z.getinfo(MANIFEST).file_size > 16 * 1024**2:
                raise ValueError("归档清单过大")
            index = json.loads(z.read(MANIFEST))
            records = index["files"]
            if (
                index.get("schema_version") != "2.0-workspace-backup"
                or set(names) != {MANIFEST, *records}
                or DATABASE not in records
            ):
                raise ValueError("归档清单与文件集合不匹配")
            for member in members:
                if member.filename == MANIFEST:
                    continue
                if member.is_dir() or stat.S_ISLNK(member.external_attr >> 16):
                    raise ValueError("归档仅接收普通文件")
                safe = out.joinpath(*data_name(member.filename).parts)
                safe.parent.mkdir(parents=True, exist_ok=True)
                if member.file_size != records[member.filename]["bytes"]:
                    raise ValueError("归档文件的登记大小不符")
                with z.open(member) as src, safe.open("xb") as dest:
                    shutil.copyfileobj(src, dest, length=1024**2)
                if file_record(safe) != records[member.filename]:
                    raise ValueError(f"归档成员摘要核验失败 {member.filename}")
        check_database(out / DATABASE)
        os.rename(out, destination)
    return len(records)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["backup", "restore"])
    p.add_argument("zip", type=Path)
    p.add_argument("--workspace", type=Path, default=ROOT / "workspace")
    a = p.parse_args()
    count = (
        archive_workspace(a.workspace, a.zip)
        if a.action == "backup"
        else restore_workspace(a.zip, a.workspace)
    )
    print(f"{a.action} · 已核验 {count} 个工作区文件")


if __name__ == "__main__":
    main()
