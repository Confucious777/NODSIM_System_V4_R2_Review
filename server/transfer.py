"""Import the current Application.export format. Archive paths are never extracted."""

import csv
import datetime as dt
import errno
from contextlib import ExitStack
from graphlib import CycleError, TopologicalSorter
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile
import zipfile
import zlib

from core import __version__ as ENGINE_VERSION
from core.registry import ASSETS, GATE, REGISTRY
from .qc import validate_csv
from .store import ROOT, Fault, digest, dumps, label, safe_relative, sha, uid
from jsonschema import Draft202012Validator
from worker.supervisor import REQUEST, RESULT, TERMINAL


MAX_ZIP_BYTES = 64 << 20
MAX_TOTAL_BYTES = 128 << 20
MAX_FILE_BYTES = 32 << 20
MAX_JSON_BYTES = 4 << 20
MAX_MEMBERS = 2048
MAX_RECORDS = 8192
MAX_PATH = 200
_JSON_DEPTH = 48
_JSON_NODES = 120_000
_CATEGORIES = ("scopes", "models", "assets", "scenarios", "configs", "decisions")
_OBJECT = frozenset("id project_id category name created_at".split())
_PROJECT = "id name description status dataset created_at updated_at"
_JOB = (
    "id job_id project_id model_id operation engine_id status phase progress request "
    "request_hash created_at started_at finished_at heartbeat_at pid pid_time exit_code "
    "error parent_job_id attempt"
)
_ART = frozenset(
    "id project_id job_id model_id role path sha256 size_bytes metadata created_at download_url".split()
)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
_HEX = re.compile(r"[0-9a-f]{64}")
_COMPONENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_EOCD = struct.Struct("<4s4H2IH")
_LOCAL = struct.Struct("<4s5H3I2H")


def require(condition, message):
    if not condition:
        raise Fault(422, "IMPORT_INVALID", message)


def budget(condition, message):
    if not condition:
        raise Fault(413, "IMPORT_LIMIT", message)


def keys(obj, fields, extra=False):
    expected = set(fields.split()) if isinstance(fields, str) else set(fields)
    require(isinstance(obj, dict), "项目记录必须是 JSON 对象")
    require(
        expected <= obj.keys() if extra else expected == obj.keys(),
        "项目记录字段缺失或含有不支持的字段："
        + ", ".join(sorted(expected ^ obj.keys()))[:180],
    )


def same(left, right):
    # Python otherwise treats true, 1 and 1.0 as interchangeable in nested metadata.
    return dumps(left) == dumps(right)


def check_schema(value, schema):
    # Stop at the first discrepancy rather than accumulating errors over hostile arrays.
    error = next(Draft202012Validator(schema).iter_errors(value), None)
    if error is not None:
        raise Fault(
            422, "IMPORT_SCHEMA", "JSON Schema 字段无效：" + error.json_path[:160]
        )


def identifier(value):
    require(isinstance(value, str) and _ID.fullmatch(value), "无效的项目记录 ID")
    return value


def date(value):
    require(
        isinstance(value, str)
        and len(value) <= 40
        and dt.datetime.fromisoformat(value).tzinfo,
        "无效的导出时间戳",
    )
    return value


def strict_json(raw):
    budget(len(raw) <= MAX_JSON_BYTES, "JSON 文件超过大小预算")

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "JSON 含有重复字段")
        return obj

    def finite(token):
        n = float(token)
        require(math.isfinite(n), "JSON 含有非有限数值")
        return n

    obj = json.loads(
        raw.decode("utf-8-sig"),
        object_pairs_hook=unique,
        parse_float=finite,
        parse_constant=finite,
    )
    count = 0

    def visit(value, depth):
        nonlocal count
        count += 1
        require(
            depth <= _JSON_DEPTH and count <= _JSON_NODES, "JSON 层数或元素数量过多"
        )
        if isinstance(value, str):
            value.encode(
                "utf-8"
            )  # Reject unpaired escaped surrogates before database or file I/O.
        elif isinstance(value, dict):
            for k, v in value.items():
                k.encode("utf-8")
                visit(v, depth + 1)
        elif isinstance(value, list):
            for v in value:
                visit(v, depth + 1)

    visit(obj, 0)
    return obj


def member_name(name):
    parts = name.split("/")
    require(len(name) <= MAX_PATH and len(parts) <= 4, "ZIP 路径过长或过深")
    for part in parts:
        require(
            _COMPONENT.fullmatch(part)
            and not part.endswith(".")
            and part.split(".")[0].upper()
            not in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *("COM" + str(i) for i in range(10)),
                *("LPT" + str(i) for i in range(10)),
            },
            "不安全的 ZIP 路径",
        )


class Archive:
    """Flat, single-disk ZIP32 from the exporter. Bound the directory before ZipFile parses it."""

    def __init__(self, data):
        require(isinstance(data, bytes), "需要 ZIP 字节流")
        budget(len(data) <= MAX_ZIP_BYTES, "ZIP 超过上传预算")
        require(len(data) >= _EOCD.size, "ZIP 文件不完整")
        signature, disk, start, entries, count, size, offset, comment = (
            _EOCD.unpack_from(data, len(data) - _EOCD.size)
        )
        require(
            signature == b"PK\x05\x06"
            and disk == start == comment == 0
            and entries == count
            and offset + size == len(data) - _EOCD.size,
            "需要当前导出的单卷 ZIP 文件",
        )
        budget(
            count <= MAX_MEMBERS and size <= MAX_MEMBERS * (46 + MAX_PATH),
            "ZIP 目录超过预算",
        )
        require(data[-42:-38] != b"PK\x06\x07", "不支持 ZIP64 目录")
        self.data = memoryview(data)
        self.remaining = {}
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            require(
                len(infos) == count and archive.start_dir == offset,
                "ZIP 目录数量或位置不符",
            )
            total = cursor = 0
            seen = set()
            for i in sorted(infos, key=lambda x: x.header_offset):
                name = (
                    i.orig_filename
                )  # ZipInfo.filename can already have normalized backslashes or NULs.
                member_name(name)
                require(
                    name == i.filename and name.casefold() not in seen,
                    "ZIP 内文件名重复或不规范",
                )
                seen.add(name.casefold())
                require(
                    not (i.flag_bits & ~0x800 or i.extra or i.comment or i.volume)
                    and i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "不支持的 ZIP 文件属性或压缩方法",
                )
                require(
                    stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG)
                    and not i.external_attr & 0x458,
                    "ZIP 只能包含普通文件",
                )
                require(
                    i.compress_type != zipfile.ZIP_STORED
                    or i.compress_size == i.file_size,
                    "未压缩文件大小不符",
                )
                total += i.file_size
                budget(
                    i.file_size <= MAX_FILE_BYTES and total <= MAX_TOTAL_BYTES,
                    "ZIP 解压大小超过预算",
                )
                require(
                    i.header_offset == cursor and cursor + _LOCAL.size <= offset,
                    "ZIP 本地记录不连续",
                )
                sig, _, flags, method, _, _, crc, packed, unpacked, nlen, extra = (
                    _LOCAL.unpack_from(data, cursor)
                )
                cursor += _LOCAL.size
                require(
                    sig == b"PK\x03\x04"
                    and not extra
                    and (flags, method, crc, packed, unpacked)
                    == (
                        i.flag_bits,
                        i.compress_type,
                        i.CRC,
                        i.compress_size,
                        i.file_size,
                    )
                    and data[cursor : cursor + nlen] == name.encode("ascii"),
                    "ZIP 文件头与目录不符",
                )
                cursor += nlen
                self.remaining[name] = (i, cursor)
                cursor += packed
            require(cursor == offset, "ZIP 含有未登记的数据")

    def take(self, name, limit=None):
        require(name in self.remaining, "导出包缺少或重复引用文件：" + name)
        info, start = self.remaining.pop(name)
        if limit is not None:
            budget(info.file_size <= limit, name + " 超过大小预算")
        packed = self.data[start : start + info.compress_size]
        if info.compress_type == zipfile.ZIP_STORED:
            raw = bytes(packed)
        else:
            # ZipExtFile truncates at the claimed length. Validate the actual end of the deflate stream too.
            inflater = zlib.decompressobj(-15)
            raw = inflater.decompress(packed, info.file_size + 1)
            require(
                inflater.eof
                and not inflater.unused_data
                and not inflater.unconsumed_tail,
                "ZIP 压缩数据边界不符",
            )
        require(
            len(raw) == info.file_size and zlib.crc32(raw) == info.CRC,
            "ZIP 字节数或 CRC 不符",
        )
        return raw

    def json(self, name):
        return strict_json(self.take(name, MAX_JSON_BYTES))


def ordered(rows, parent_key):
    """Validate complete, acyclic, same-collection ancestry without recursing over untrusted depth."""
    graph = {}
    for oid, row in rows.items():
        parent = row.get(parent_key)
        require(
            parent is None or identifier(parent) in rows,
            "版本父记录不在同一项目或类别中",
        )
        graph[oid] = () if parent is None else (parent,)
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError as e:
        raise Fault(422, "IMPORT_LINEAGE", "版本父记录存在循环") from e


_REF = {
    name: kind
    for kind, names in {
        "projects": ("project",),
        "scopes": ("scope",),
        "models": ("model", "model_version"),
        "assets": ("asset", "mask_asset", "input_asset", "gate_manifest_asset"),
        "scenarios": ("scenario",),
        "configs": ("config",),
        "decisions": ("decision",),
        "jobs": ("job", "source_job", "parent_job"),
        "artifacts": ("artifact", "result"),
    }.items()
    for name in names
}
_SCIENTIFIC_IDS = {
    "engine",
    "sample",
    "node",
    "edge",
    "well",
    "case",
    "roi",
    "cell",
    "voxel",
    "layer",
    "block",
}


class Snapshot:
    def __init__(self, store, archive, stage):
        self.store, self.zip, self.stage = store, archive, stage
        self.project = archive.json("project.json")
        keys(self.project, _PROJECT)
        self.old = identifier(self.project["id"])
        self.pid = uid("project")
        self.ids = {self.old: ("projects", self.pid)}
        label(self.project["name"])
        require(
            isinstance(self.project["description"], str)
            and len(self.project["description"]) <= 3000
            and self.project["status"] in ("active", "archived")
            and self.project["dataset"] in ("yingmai", None),
            "不支持的项目元数据",
        )
        date(self.project["created_at"])
        date(self.project["updated_at"])
        self.baseline = self.project["dataset"] == "yingmai"
        self.special = (
            {
                self.old + suffix: self.pid + suffix
                for suffix in ("-domain", "-static", "-synthetic")
            }
            if self.baseline
            else {}
        )
        registry = archive.json("registry.json")
        keys(registry, _CATEGORIES)
        self.groups = {cat: self.index(registry[cat], cat) for cat in _CATEGORIES}
        self.jobs = self.index(archive.json("jobs.json"), "jobs")
        self.arts = self.index(archive.json("artifacts.json"), "artifacts")
        self.object_rows = []
        self.job_rows = []
        self.art_rows = []
        self.verified_files = {}

    def index(self, records, kind):
        require(isinstance(records, list), "导出登记册必须是数组")
        budget(len(self.ids) + len(records) <= MAX_RECORDS, "项目记录过多")
        rows = {}
        for row in records:
            require(
                isinstance(row, dict) and row.get("project_id") == self.old,
                "登记记录归属不同项目",
            )
            oid = identifier(row.get("id"))
            require(oid not in self.ids, "导出包内记录 ID 重复")
            date(row["created_at"])
            if kind in _CATEGORIES:
                keys(row, _OBJECT, extra=True)
                require(
                    row["category"] == kind and label(row["name"]) == row["name"],
                    "登记记录类别或名称不符",
                )
            self.ids[oid] = (
                kind,
                self.special[oid] if oid in self.special else uid(kind[:-1]),
            )
            rows[oid] = row
        return rows

    def ref(self, old, kind):
        value = self.ids.get(identifier(old))
        require(value and value[0] == kind, "导出包缺少同项目的 " + kind + " 引用")
        return value[1]

    def rebind(self, value, category):
        if isinstance(value, list):
            return [self.rebind(v, category) for v in value]
        if not isinstance(value, dict):
            return value
        result = {}
        pinned_builtin = False
        if "asset_id" in value and "sha256" in value:
            aid = value["asset_id"]
            if isinstance(aid, str) and aid.startswith("builtin."):
                canonical = ASSETS.get(value.get("role"))
                require(
                    self.baseline and canonical and aid == canonical["asset_id"],
                    "未登记的内置输入引用",
                )
                self.verify_local(
                    ROOT,
                    canonical["path"],
                    canonical["sha256"],
                    canonical["size_bytes"],
                )
                pinned_builtin = True
            else:
                self.ref(aid, "assets")
                canonical = self.groups["assets"][aid]
            for field in ("role", "sha256", "size_bytes", "unit"):
                if field in value:
                    require(
                        field in canonical and same(value[field], canonical[field]),
                        "配置内的输入元数据与资产不符",
                    )
        for key, v in value.items():
            if key == "asset_id" and pinned_builtin:
                result[key] = v
                continue
            if key.endswith(("_id", "_ids")):
                base = key.rsplit("_", 1)[0]
                kind = category if base == "parent" else _REF.get(base)
                if kind:
                    if v is None:
                        result[key] = None
                    elif key.endswith("_ids"):
                        require(isinstance(v, list), "复数引用必须是 ID 数组")
                        result[key] = [self.ref(item, kind) for item in v]
                    else:
                        result[key] = self.ref(v, kind)
                    continue
                require(base in _SCIENTIFIC_IDS, "不支持的 ID 引用字段：" + key[:100])
            require(
                key
                not in (
                    "source_ref",
                    "path",
                    "filename",
                    "artifact_manifest",
                    "__proto__",
                )
                and not key.endswith(("_path", "_url")),
                "不支持的文件或地址引用：" + key[:100],
            )
            result[key] = self.rebind(v, category)
        return result

    def verify_local(self, root, rel, expected, size):
        # Only callers holding installation metadata may supply root and rel.
        path = safe_relative(root, rel)
        if path not in self.verified_files:
            require(path.is_file(), "本机缺少已登记的不可变输入")
            self.verified_files[path] = (path.stat().st_size, digest(path))
        require(
            self.verified_files[path] == (size, expected),
            "本机不可变输入的字节数或 SHA-256 不符",
        )

    def save(self, *parts, raw):
        dest = self.stage.joinpath(
            *parts
        )  # Only generated IDs, verified digests and local constant filenames.
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(raw)

    def add_object(self, row, body):
        cat = row["category"]
        self.object_rows.append(
            (
                self.ref(row["id"], cat),
                self.pid,
                cat,
                row["name"],
                dumps(body),
                row["created_at"],
            )
        )

    def assets(self):
        handoff = {}
        if self.baseline:
            # Only _seed creates handoff assets. Never resolve a reference supplied by the incoming registry.
            handoff = {
                a["sha256"]: a
                for a in self.store.list_objects("yingmai", "assets")
                if a["storage"] == "handoff"
            }
        saved = set()
        for row in self.groups["assets"].values():
            body = {k: v for k, v in row.items() if k not in _OBJECT}
            h, size = body["sha256"], body["size_bytes"]
            require(
                isinstance(h, str)
                and _HEX.fullmatch(h)
                and type(size) is int
                and size >= 0
                and isinstance(body["source_ref"], str),
                "资产摘要或大小格式不正确",
            )
            if body["storage"] == "handoff":
                trusted = handoff.pop(h, None)
                require(trusted is not None, "找不到匹配的本机基线资产，或资产重复")
                body["source_ref"] = trusted["source_ref"]
                require(
                    row["name"] == trusted["name"]
                    and same(
                        body, {k: v for k, v in trusted.items() if k not in _OBJECT}
                    ),
                    "基线资产登记元数据不符",
                )
                self.verify_local(ROOT / "handoff", trusted["source_ref"], h, size)
            elif body["storage"] == "workspace":
                keys(
                    body,
                    "role unit qc sha256 size_bytes format storage source_ref status data_kind",
                )
                name = row["name"]
                require(
                    name.lower().endswith(".csv")
                    and not re.search(r"[\\/:\x00-\x1f]", name)
                    and body["format"] == "csv"
                    and body["status"] == "validated"
                    and body["data_kind"] in ("field", "real_index", "synthetic"),
                    "不支持的工程资产",
                )
                raw = self.zip.take("assets/" + row["id"] + ".csv", 4 << 20)
                require(
                    len(raw) == size and sha(raw) == h, "工程表字节数或 SHA-256 不符"
                )
                text = raw.decode("utf-8")
                require("\0" not in text, "工程表包含无效字符")
                require(
                    len(next(csv.reader(io.StringIO(text)), [])) <= 256,
                    "工程表列数过多",
                )
                qc = validate_csv(body["role"], body["unit"], text)
                require(same(body["qc"], qc), "工程表 QC 与单位、表头或实际数据不符")
                body["source_ref"] = f"blobs/{self.pid}/{h}"
                if h not in saved:
                    self.save("blobs", self.pid, h, raw=raw)
                    saved.add(h)
            else:
                raise Fault(422, "IMPORT_ASSET", "不支持的资产存储类型")
            self.add_object(row, body)
        require(not handoff, "项目缺少已登记的不可变基线资产")

    def objects(self):
        if self.baseline:
            for suffix, cat in (
                ("-domain", "scopes"),
                ("-static", "models"),
                ("-synthetic", "models"),
            ):
                canonical = self.store.obj("yingmai" + suffix, cat, "yingmai")
                expected = {k: v for k, v in canonical.items() if k not in _OBJECT}
                if "scope_id" in expected:
                    expected["scope_id"] = self.old + "-domain"
                row = self.groups[cat].get(self.old + suffix)
                require(
                    row
                    and row["name"] == canonical["name"]
                    and same(
                        expected, {k: v for k, v in row.items() if k not in _OBJECT}
                    ),
                    "英买基线的研究域或模型签名不匹配",
                )
        derived = set()
        for cat, rows in self.groups.items():
            if cat == "assets":
                continue
            for oid in ordered(rows, "parent_id"):
                row = rows[oid]
                body = {k: v for k, v in row.items() if k not in _OBJECT}
                if cat == "models":
                    source = body.get("source_job_id")
                    parent = rows.get(body["parent_id"], {})
                    require(
                        type(body["version"]) is int
                        and body["version"] == parent.get("version", 0) + 1
                        and body["data_kind"] in ("field", "real_index", "synthetic")
                        and parent.get("data_kind", body["data_kind"])
                        == body["data_kind"],
                        "模型版本或数据域沿革不符",
                    )
                    if source is not None:
                        self.ref(source, "jobs")
                        j = self.jobs[source]
                        require(
                            j["status"] == "succeeded"
                            and j["operation"] in ("build_network", "reduce_network")
                            and source not in derived
                            and j["model_id"] == body["parent_id"]
                            and body["dataset"] is None
                            and body["stage"] == result_stage(body["data_kind"])
                            and body.pop("artifact_manifest")
                            == f"/api/v1/jobs/{source}/manifest",
                            "派生模型与来源任务不符",
                        )
                        derived.add(source)
                    elif oid not in self.special:
                        require(
                            body["stage"] == "static_candidate"
                            and body["dataset"] == parent.get("dataset"),
                            "模型未绑定相应的基线或计算成果",
                        )
                # The series workspace saves its selected artifact as parameters.run.
                if cat == "configs" and body.get("module") in ("history", "simulation"):
                    params = body.get("parameters")
                    if isinstance(params, dict) and params.get("run") not in (
                        "baseline",
                        None,
                        "",
                    ):
                        body["parameters"] = dict(
                            params, run=self.ref(params["run"], "artifacts")
                        )
                body = self.rebind(body, cat)
                if cat == "models" and body.get("source_job_id"):
                    body["artifact_manifest"] = (
                        "/api/v1/jobs/" + body["source_job_id"] + "/manifest"
                    )
                self.add_object(row, body)
        require(
            derived
            == {
                j["id"]
                for j in self.jobs.values()
                if j["status"] == "succeeded"
                and j["operation"] in ("build_network", "reduce_network")
            },
            "缺少任务产生的模型版本",
        )

    def gates(self):
        gates = self.zip.json("gate.json")
        models = self.groups["models"]
        require(
            isinstance(gates, list) and len(gates) == len(models), "计算记录与模型数量不符"
        )
        template = self.store.gate("yingmai-static")
        seen = set()
        for gate in gates:
            mid = identifier(gate["model_id"])
            require(mid in models and mid not in seen, "计算记录对应的模型重复或不存在")
            seen.add(mid)
            m = models[mid]
            expected = dict(
                template,
                model_id=mid,
                stage=m["stage"],
                data_kind=m["data_kind"],
                synthetic_ready=m["stage"] == "synthetic_ready",
            )
            require(same(gate, expected), "工程计算记录与本机审定规则不符")

    def index_results(self):
        by_job = {jid: {} for jid in self.jobs}
        for a in self.arts.values():
            jid, role = a["job_id"], a["role"]
            if isinstance(role, str) and role.startswith("download."):
                role = a[
                    "source_role"
                ]  # Check the full local descriptor against the manifest in results().
            self.ref(jid, "jobs")
            require(role not in by_job[jid], "同一任务含有重复的产物角色")
            by_job[jid][role] = a
            if role == "provenance":
                require(
                    isinstance(a["sha256"], str) and _HEX.fullmatch(a["sha256"]),
                    "来源记录摘要无效",
                )
                self.ids[jid] = ("jobs", imported_job_id(self.pid, a["sha256"]))
        require(
            len(set(self.ids.values())) == len(self.ids), "导出包含有重复的来源任务"
        )
        return by_job

    def job_request(self, j):
        keys(j, _JOB)
        jid, mid, req = j["id"], j["model_id"], j["request"]
        require(j["status"] in TERMINAL, "存在未结束的任务，请在任务结束后重新导出")
        require(
            jid == j["job_id"] and j["pid"] is None and j["pid_time"] is None,
            "不支持导入实时进程记录",
        )
        require(type(j["attempt"]) is int and j["attempt"] >= 1, "任务尝试次数无效")
        parent = self.jobs.get(j["parent_job_id"], {})
        require(
            j["attempt"] == parent.get("attempt", 0) + 1
            and all(
                parent.get(k, j[k]) == j[k]
                for k in ("model_id", "engine_id", "operation")
            ),
            "任务重试沿革不符",
        )
        for k in ("started_at", "heartbeat_at"):
            if j[k] is not None:
                date(j[k])
        date(j["finished_at"])
        require(j["error"] is None or isinstance(j["error"], str), "任务错误记录无效")
        require(
            j["exit_code"] is None
            or type(j["exit_code"]) is int
            and -(2**63) <= j["exit_code"] < 2**63,
            "任务退出码无效",
        )
        require(
            j["progress"] is None
            or type(j["progress"]) in (int, float)
            and 0 <= j["progress"] <= 1,
            "任务进度无效",
        )
        if j["status"] == "succeeded":
            require(
                j["phase"] == "complete"
                and j["progress"] == 1
                and j["exit_code"] == 0
                and j["error"] is None
                and j["started_at"] is not None,
                "成功任务记录不完整",
            )
        else:
            require(j["phase"] == j["status"], "任务状态与阶段不一致")
        check_schema(req, REQUEST)
        require(
            j["request_hash"] == sha(dumps(req).encode())
            and all(
                req.get(k) == v
                for k, v in {
                    "job_id": jid,
                    "project_id": self.old,
                    "model_version_id": mid,
                    "engine_id": j["engine_id"],
                    "operation": j["operation"],
                    "engine_version": ENGINE_VERSION,
                }.items()
            ),
            "任务请求摘要或上下文不符",
        )
        engine = REGISTRY.get(req["engine_id"])
        require(
            engine
            and engine.roles
            and engine.kind == req["data_kind"]
            and engine.operation == j["operation"]
            and req.get("gate_manifest_asset_id") is None,
            "未登记的引擎、版本或数据域",
        )
        self.ref(mid, "models")
        require(
            self.baseline
            and mid
            == self.old + ("-synthetic" if engine.kind == "synthetic" else "-static")
            and self.groups["models"][mid]["data_kind"] == engine.kind,
            "请求未绑定已核验的本机基线模型",
        )
        require(
            same(req.get("resource_limits"), {"max_threads": 2, "memory_mb": 6144}),
            "不支持的任务资源配置",
        )
        check_schema(req["config"], engine.parameter_schema)
        expected = []
        for role in engine.roles:
            a = ASSETS[role]
            self.verify_local(ROOT, a["path"], a["sha256"], a["size_bytes"])
            expected.append({k: a[k] for k in ("role", "asset_id", "sha256")})
        require(
            same(req["inputs"], expected), "任务输入的角色、资产 ID 或 SHA-256 不匹配"
        )
        rebound = dict(
            req,
            job_id=self.ref(jid, "jobs"),
            project_id=self.pid,
            model_version_id=self.ref(mid, "models"),
        )
        if req.get("scenario_id") is not None:
            rebound["scenario_id"] = self.ref(req["scenario_id"], "scenarios")
        return req, rebound, engine

    def provenance(self, raw, h, req, engine):
        prov = strict_json(raw)
        historical = dict(req)
        for k in ("job_id", "project_id", "model_version_id", "scenario_id"):
            if k in historical and historical[k] is not None:
                historical[k] = identifier(prov[k])
            else:
                require(prov[k] is None, "来源记录引用了其他工况")
        if req["job_id"] != imported_job_id(req["project_id"], h):
            require(same(historical, req), "原始任务与来源记录的标识不符")
        require(
            historical["model_version_id"]
            == historical["project_id"]
            + ("-synthetic" if engine.kind == "synthetic" else "-static"),
            "来源记录的原始模型不匹配",
        )
        require(
            prov["request_sha256"] == sha(dumps(historical).encode()),
            "来源记录的原始请求摘要不符",
        )
        require(
            all(
                same(prov[k], req[k])
                for k in (
                    "schema_version",
                    "engine_id",
                    "engine_version",
                    "operation",
                    "data_kind",
                    "resource_limits",
                )
            ),
            "产物来源与引擎上下文不符",
        )
        expected_config = {
            k: v["default"]
            for k, v in engine.parameter_schema["properties"].items()
            if "default" in v
        }
        expected_config.update(req["config"])
        pins = [
            dict(
                pin,
                canonical_asset_id=pin["asset_id"],
                size_bytes=ASSETS[pin["role"]]["size_bytes"],
                source=ASSETS[pin["role"]]["path"],
            )
            for pin in req["inputs"]
        ]
        require(
            same(prov["config"], expected_config)
            and same(prov["inputs"], pins)
            and prov["inputs_mode"] == "declared"
            and prov["model_stage"] == result_stage(engine.kind)
            and same(prov["field_gate"], GATE),
            "来源记录的配置、输入或计算条件不符",
        )
        if "source_manifest_sha256" in prov:
            path = ROOT / "core/engines/SOURCES.json"
            self.verify_local(
                ROOT,
                "core/engines/SOURCES.json",
                prov["source_manifest_sha256"],
                path.stat().st_size,
            )

    def results(self, j, engine, artifacts, stem, new_req):
        m = self.zip.json(stem + "published/result_manifest.json")
        check_schema(m, RESULT)
        require(
            m["status"] == "succeeded"
            and m["model_stage"] == result_stage(engine.kind)
            and m["blockers"] == []
            and m.get("error") is None
            and m["metrics"].get("field_solver_ready") is False
            and all(
                m.get(k) == j["request"][k]
                for k in (
                    "job_id",
                    "model_version_id",
                    "operation",
                    "engine_version",
                    "data_kind",
                )
            ),
            "成果清单与任务上下文或计算条件不符",
        )
        expected = set(engine.outputs) | {"provenance"}
        require(
            artifacts.keys() == expected
            and len(m["artifacts"]) == len(expected)
            and {a["role"] for a in m["artifacts"]} == expected,
            "成果清单或登记表的已发布产物不完整",
        )
        for meta in m["artifacts"]:
            role = meta["role"]
            row = artifacts[role]
            name = artifact_filename(engine.engine_id, role)
            local_meta = dict(
                meta, role="download." + role, source_role=role, download_only=True
            )
            if row["role"] == role:
                export_meta = meta
            else:
                require(
                    j["id"]
                    == imported_job_id(self.old, artifacts["provenance"]["sha256"]),
                    "下载专用记录未绑定该项目的历史任务",
                )
                export_meta = local_meta
            keys(row, _ART | export_meta.keys())
            require(
                row["model_id"] == j["model_id"]
                and row["path"] == meta["relative_path"] == name
                and row["download_url"]
                == "/api/v1/artifacts/" + row["id"] + "/download"
                and type(meta["size_bytes"]) is int
                and meta["size_bytes"] > 0
                and meta["data_kind"] == engine.kind
                and meta.get("coordinate_domain")
                == ("native_index" if engine.kind == "real_index" else "synthetic_case")
                and same(strict_json(row["metadata"].encode()), export_meta)
                and same({k: row[k] for k in export_meta}, export_meta),
                "产物登记元数据与清单或引擎契约不符",
            )
            raw = self.zip.take(stem + "published/" + name)
            require(
                len(raw) == meta["size_bytes"] and sha(raw) == meta["sha256"],
                "已发布产物的大小或 SHA-256 不符",
            )
            if role == "provenance":
                self.provenance(raw, meta["sha256"], j["request"], engine)
            self.save("runs", new_req["job_id"], "published", name, raw=raw)
            self.art_rows.append(
                (
                    self.ref(row["id"], "artifacts"),
                    self.pid,
                    new_req["job_id"],
                    new_req["model_version_id"],
                    local_meta["role"],
                    name,
                    meta["sha256"],
                    len(raw),
                    dumps(local_meta),
                    row["created_at"],
                )
            )
        m.update(job_id=new_req["job_id"], model_version_id=new_req["model_version_id"])
        self.save(
            "runs",
            new_req["job_id"],
            "published",
            "result_manifest.json",
            raw=dumps(m).encode(),
        )

    def runs(self, by_job):
        for jid in ordered(self.jobs, "parent_job_id"):
            j = self.jobs[jid]
            req, rebound, engine = self.job_request(j)
            new_jid = rebound["job_id"]
            stem = "runs/" + jid + "/"
            if (
                j["status"] == "succeeded"
                or stem + "request.json" in self.zip.remaining
            ):
                require(
                    same(self.zip.json(stem + "request.json"), req),
                    "运行目录的请求与数据库请求不一致",
                )
                self.save("runs", new_jid, "request.json", raw=dumps(rebound).encode())
            if stem + "worker.log" in self.zip.remaining:
                raw = self.zip.take(stem + "worker.log", 4 << 20)
                raw.decode("utf-8")
                self.save("runs", new_jid, "worker.log", raw=raw)
            if j["status"] == "succeeded":
                self.results(j, engine, by_job[jid], stem, rebound)
            else:
                require(not by_job[jid], "未成功的任务含有已发布产物")
            stored = {
                **j,
                "id": new_jid,
                "project_id": self.pid,
                "model_id": rebound["model_version_id"],
                "parent_job_id": (
                    self.ref(j["parent_job_id"], "jobs") if j["parent_job_id"] else None
                ),
                "request": dumps(rebound),
                "request_hash": sha(dumps(rebound).encode()),
            }
            self.job_rows.append(stored)

    def validate(self):
        report = self.zip.take("report.md", 32 << 10).decode("utf-8")
        heading = f"# {self.project['name']}\n\n导出时间 "
        require(report.startswith(heading), "项目报告与登记项目不符")
        stamp, separator, body = report[len(heading) :].partition("\n\n")
        date(stamp)
        summary = (
            f"模型版本 {len(self.groups['models'])} 个，任务 {len(self.jobs)} 个，已登记产物 {len(self.arts)} 个。\n\n"
            "参考包保留相对路径与 SHA-256。工程上传资料和发布成果随包保存。计算条件及所用资料见 gate.json。\n"
        )
        require(separator and body == summary, "项目报告含有不支持的内容或数量不符")
        by_job = self.index_results()
        self.objects()
        self.gates()
        self.assets()
        self.runs(by_job)
        require(
            not self.zip.remaining,
            "导出包含有未登记或不支持的文件：" + next(iter(self.zip.remaining), ""),
        )

    def publish(self, worker):
        project = dict(self.project, id=self.pid)
        # Commit is the point of visibility. Rollback callbacks stay armed through SQLite commit.
        with ExitStack() as undo:
            with self.store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute(
                    "INSERT INTO projects(id,name,description,status,dataset,created_at,updated_at) "
                    "VALUES(:id,:name,:description,:status,:dataset,:created_at,:updated_at)",
                    project,
                )
                c.executemany(
                    "INSERT INTO objects(id,project_id,category,name,body,created_at) VALUES(?,?,?,?,?,?)",
                    self.object_rows,
                )
                cols = [
                    k for k in _JOB.split() if k != "job_id"
                ]  # Constant migration column names only.
                c.executemany(
                    f"INSERT INTO jobs({','.join(cols)}) VALUES({','.join(':' + k for k in cols)})",
                    self.job_rows,
                )
                c.executemany(
                    "INSERT INTO artifacts(id,project_id,job_id,model_id,role,path,sha256,size_bytes,metadata,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    self.art_rows,
                )
                for j in self.job_rows:
                    worker._event(
                        c, j["id"], "imported", "已从项目导出包恢复历史任务记录"
                    )
                for kind in ("blobs", "runs"):
                    staging = self.stage / kind
                    if not staging.is_dir():
                        continue
                    dest = self.store.base / kind
                    try:
                        dest.mkdir()
                    except FileExistsError:
                        pass
                    else:
                        undo.callback(remove_if_empty, dest)
                    st = dest.lstat()
                    require(
                        stat.S_ISDIR(st.st_mode)
                        and not getattr(st, "st_file_attributes", 0) & 0x400
                        and dest.resolve() == dest,
                        "目标存储目录不是本机工作区内的普通目录",
                    )
                    for source in staging.iterdir():
                        target = dest / source.name
                        require(not os.path.lexists(target), "新的导入目标目录已存在")
                        source.rename(target)
                        undo.callback(shutil.rmtree, target)
            undo.pop_all()
        return project


# These filenames are produced by the installed v1 adapters. Metadata can select a registered role,
# but cannot supply a filesystem name (including the filename ultimately offered for download).
_RESULT_FILES = {
    name.split(".")[0]: name
    for name in (
        "topology_metrics.json",
        "topology_membership.npz",
        "labels.npy",
        "interface_features.npz",
        "static_summary.json",
        "roi_state.npz",
        "balance.csv",
        "roi_geometry.npz",
        "schur_comparison.json",
        "well_series.csv",
        "well_balance.csv",
        "well_controls.json",
        "ensemble_parameters.npz",
        "assimilation_metrics.json",
        "provenance.json",
    )
}
_RESULT_FILES.update(
    classification="classes.npy", history_series="synthetic_history.csv"
)


def artifact_filename(engine_id, role):
    if role in ("nodes", "edges"):
        return role + (".csv" if engine_id == "yingmai.static24" else ".npz")
    require(role in _RESULT_FILES, "不支持此版本的产物角色")
    return _RESULT_FILES[role]


def result_stage(kind):
    return "synthetic_ready" if kind == "synthetic" else "index_only"


def imported_job_id(pid, provenance_sha):
    # Bind an imported run to its original, byte-immutable receipt across repeated exports.
    return "job-import-" + sha((pid + "\0" + provenance_sha).encode())[:32]


def remove_if_empty(path):
    try:
        path.rmdir()
    except OSError as e:
        if e.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
            raise


def import_project(app, payload: bytes):
    """Return a fresh Store.project-shaped dict, or raise Fault for an unsupported or invalid export."""
    try:
        archive = Archive(payload)
        with tempfile.TemporaryDirectory(
            prefix=".project-import-", dir=app.s.base
        ) as stage:
            snapshot = Snapshot(app.s, archive, Path(stage))
            snapshot.validate()
            return snapshot.publish(app.worker)
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
        OverflowError,
        struct.error,
        zipfile.BadZipFile,
        NotImplementedError,
        zlib.error,
        csv.Error,
    ) as e:
        raise Fault(
            422, "IMPORT_INVALID", "项目包或登记数据无效：" + str(e)[:160]
        ) from e
