"""Transactional project catalog. Scientific data live in files, catalog keys are project scoped."""

import contextlib, datetime as dt, hashlib, json, os, re, sqlite3, uuid
from pathlib import Path
from .qc import validate_csv

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / "workspace"


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def uid(prefix):
    return prefix + "-" + uuid.uuid4().hex[:16]


def dumps(v):
    return json.dumps(
        v, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def sha(data):
    return hashlib.sha256(data).hexdigest()


def jsonfile(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Fault(Exception):
    def __init__(self, status, code, message, blockers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.blockers = blockers or []


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 180:
        raise Fault(422, "NAME", "名称须为 1–180 个字符")
    return value.strip()


def safe_relative(root, relative):
    if (
        not isinstance(relative, str)
        or not relative
        or "\\" in relative
        or ":" in relative
        or ".." in Path(relative).parts
        or Path(relative).is_absolute()
    ):
        raise Fault(422, "PATH", "无效的相对文件引用")
    resolved = (root / relative).resolve()
    if not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise Fault(422, "PATH", "文件引用超出项目目录")
    return resolved


FIELD_GAPS = [
    ("registration", "独立空间配准、CRS 和时深标定"),
    ("wells", "现场井轨迹、完井段和井指数 WI"),
    ("effective_matrix", "独立有效储层 / M_matrix 掩膜"),
    ("physics", "标定孔隙体积、流动和交换传导系数"),
    ("fluids", "初态、PVT、相渗及物性单位审定"),
    ("observations", "现场注采、控制历史和独立验证时段"),
]


class Store:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.base.mkdir(exist_ok=True, parents=True)
        self.database = self.base / "platform.sqlite3"
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version > 2:
                raise Fault(409, "WORKSPACE_VERSION", "工作区由更新版本创建")
            if version == 0:
                c.executescript(
                    (ROOT / "server/migrations/001.sql").read_text(encoding="utf-8-sig")
                )
            if not c.execute("SELECT 1 FROM projects WHERE id='yingmai'").fetchone():
                self._project(
                    c,
                    "yingmai",
                    "英买二 · 地震 NODSIM",
                    "真实索引域、单相 ROI 与独立合成算例",
                    "yingmai",
                )
                self._seed(c, "yingmai")

    @contextlib.contextmanager
    def db(self):
        c = sqlite3.connect(self.database, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def _project(self, c, pid, name, desc, dataset):
        c.execute(
            "INSERT INTO projects VALUES(?,?,?,?,?,?,?)",
            (pid, name, desc, "active", dataset, now(), now()),
        )

    def _obj(self, c, pid, category, name, body, oid=None):
        oid = oid or uid(category[:-1])
        c.execute(
            "INSERT INTO objects VALUES(?,?,?,?,?,?)",
            (oid, pid, category, name, dumps(body), now()),
        )
        return oid

    def _seed(self, c, pid):
        sid = self._obj(
            c,
            pid,
            "scopes",
            "英买二 · 原生 IL / XL / k",
            {
                "coordinate_domain": "native_index",
                "data_kind": "real_index",
                "crs": None,
                "depth_unit": None,
            },
            pid + "-domain",
        )
        self._obj(
            c,
            pid,
            "models",
            "全区几何候选 · block16",
            {
                "scope_id": sid,
                "data_kind": "real_index",
                "stage": "index_only",
                "parent_id": None,
                "dataset": "yingmai",
                "version": 1,
                "coordinate_domain": "native_index",
            },
            pid + "-static",
        )
        self._obj(
            c,
            pid,
            "models",
            "独立合成 · 井控与同化",
            {
                "data_kind": "synthetic",
                "stage": "synthetic_ready",
                "parent_id": None,
                "dataset": "synthetic",
                "version": 1,
                "coordinate_domain": "synthetic",
            },
            pid + "-synthetic",
        )
        hashes = json.loads(
            (ROOT / "handoff/SHA256_manifest.json").read_text(encoding="utf-8-sig")
        )
        for rel, h in hashes.items():
            if not (
                rel.startswith("07_")
                and rel.endswith(".zip")
                and "产能预测" not in rel
                or rel.endswith("yingmai_roi24_raw.npz")
            ):
                continue
            p = ROOT / "handoff" / rel
            self._obj(
                c,
                pid,
                "assets",
                p.name,
                {
                    "role": "reference_bundle" if p.suffix == ".zip" else "roi24",
                    "sha256": h,
                    "size_bytes": p.stat().st_size,
                    "format": p.suffix[1:],
                    "source_ref": rel,
                    "storage": "handoff",
                    "data_kind": "real_index",
                    "unit": None,
                    "status": "verified",
                    "coordinate_domain": "native_index",
                },
            )

    def project(self, pid, write=False):
        with self.db() as c:
            r = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if r is None:
            raise Fault(404, "PROJECT", "项目不存在")
        if write and r["status"] == "archived":
            raise Fault(409, "ARCHIVED", "归档项目为只读")
        return dict(r)

    def projects(self):
        with self.db() as c:
            return [
                dict(r) for r in c.execute("SELECT * FROM projects ORDER BY created_at")
            ]

    def new_project(self, body):
        name = label(body.get("name"))
        pid = uid("project")
        origin = body.get("import_from")
        if origin not in ("yingmai", None, ""):
            raise Fault(422, "SOURCE", "请选择已登记的英买基线")
        with self.db() as c:
            self._project(
                c,
                pid,
                name,
                str(body.get("description", ""))[:3000],
                "yingmai" if origin else None,
            )
            if origin:
                self._seed(c, pid)
        return self.project(pid)

    def update_project(self, pid, b):
        p = self.project(pid)
        name = label(b.get("name", p["name"]))
        state = b.get("status", p["status"])
        if state not in ("active", "archived"):
            raise Fault(422, "STATUS", "未知项目状态")
        with self.db() as c:
            c.execute(
                "UPDATE projects SET name=?,description=?,status=?,updated_at=? WHERE id=?",
                (
                    name,
                    str(b.get("description", p["description"]))[:3000],
                    state,
                    now(),
                    pid,
                ),
            )
        return self.project(pid)

    @staticmethod
    def _render(row):
        a = dict(row)
        body = json.loads(a.pop("body"))
        return {**body, **a}

    def obj(self, oid, category=None, pid=None):
        with self.db() as c:
            r = c.execute("SELECT * FROM objects WHERE id=?", (oid,)).fetchone()
        if (
            not r
            or category
            and r["category"] != category
            or pid
            and r["project_id"] != pid
        ):
            raise Fault(404, "REFERENCE", "项目内没有此记录")
        return self._render(r)

    def list_objects(self, pid, category):
        self.project(pid)
        with self.db() as c:
            return [
                self._render(r)
                for r in c.execute(
                    "SELECT * FROM objects WHERE project_id=? AND category=? ORDER BY created_at,id",
                    (pid, category),
                )
            ]

    def add_object(self, pid, cat, b):
        self.project(pid, True)
        name = label(b.get("name"))
        body = {
            k: v
            for k, v in b.items()
            if k
            not in (
                "id",
                "category",
                "project_id",
                "created_at",
                "name",
                "status",
                "dataset",
                "scientific_type",
                "artifact_bindings",
                "field_review_key",
                "configuration_id",
                "source_job_id",
                "stage",
                "version",
            )
        }
        if cat not in ("models", "scopes", "scenarios", "configs", "decisions"):
            raise Fault(422, "CATEGORY", "未知版本记录")
        for k, kind in [
            ("parent_id", cat),
            ("model_id", "models"),
            ("scope_id", "scopes"),
            ("scenario_id", "scenarios"),
            ("mask_asset_id", "assets"),
        ]:
            if body.get(k):
                self.obj(body[k], kind, pid)
        if cat == "models":
            parent = (
                self.obj(body["parent_id"], "models", pid)
                if body.get("parent_id")
                else {}
            )
            kind = body.get("data_kind", parent.get("data_kind", "real_index"))
            if (
                kind not in ("real_index", "field", "synthetic")
                or parent
                and parent["data_kind"] != kind
            ):
                raise Fault(422, "DOMAIN", "模型数据域不兼容")
            body.update(
                data_kind=kind,
                stage="static_candidate",
                version=parent.get("version", 0) + 1,
                dataset=parent.get("dataset"),
                parent_id=body.get("parent_id"),
            )
        if cat == "scopes":
            parent = self.obj(body["parent_id"], "scopes", pid) if body.get("parent_id") else None
            body["version"] = ((parent.get("version") or 1) + 1) if parent else 1
        if cat == "configs" and body.get("module") == "v3-forward-plan":
            from .forward_plans import validate_record

            validate_record(self, pid, body)
        if cat == "decisions" and body.get("decision_kind") == "completion_review":
            self._completion_review(pid, body)
        with self.db() as c:
            oid = self._obj(c, pid, cat, name, body)
        return self.obj(oid)

    def _completion_review(self, pid, body):
        from .scientific_models import load_model

        if body.get("decision_state") not in ("accepted", "excluded", "unresolved"):
            raise Fault(422, "COMPLETION_REVIEW", "请选择登记的核对意见")
        note = body.get("note", "")
        if not isinstance(note, str) or len(note) > 1200:
            raise Fault(422, "COMPLETION_REVIEW", "说明最多 1200 个字符")
        model = self.obj(body.get("model_id"), "models", pid)
        if model.get("scientific_type") != "s04_field_prior":
            raise Fault(422, "COMPLETION_REVIEW", "该模型未登记工程完井复核资料")
        completion = body.get("completion_id")
        if not isinstance(completion, str) or not any(row["id"] == completion for row in load_model(self, model)["completions"]):
            raise Fault(422, "COMPLETION_REVIEW", "所选模型未登记该完井段")
        parent = self.obj(body["parent_id"], "decisions", pid) if body.get("parent_id") else None
        if parent and any(parent.get(key) != body.get(key) for key in ("decision_kind", "model_id", "completion_id")):
            raise Fault(422, "COMPLETION_REVIEW", "上个意见与当前完井段不匹配")
        body["version"] = ((parent.get("version") or 1) + 1) if parent else 1
        body["note"] = note.strip()

    def add_asset(self, pid, b):
        self.project(pid, True)
        name = label(b.get("name"))
        role = b.get("role", "")
        unit = b.get("unit", "")
        text = b.get("content")
        if not isinstance(text, str) or len(text.encode("utf-8")) > 4 * 1024**2:
            raise Fault(413, "SIZE", "仅支持 4 MiB 以内 UTF-8 工程表")
        if not name.lower().endswith(".csv"):
            raise Fault(422, "FORMAT", "工程资料使用 CSV 文件")
        try:
            qc = validate_csv(role, unit, text)
        except (ValueError, TypeError) as e:
            raise Fault(422, "TABLE_QC", str(e)) from e
        raw = text.encode("utf-8")
        h = sha(raw)
        folder = self.base / "blobs" / pid
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / h
        if not target.is_file():
            tmp = folder / uid("import")
            tmp.write_bytes(raw)
            os.replace(tmp, target)
        with self.db() as c:
            oid = self._obj(
                c,
                pid,
                "assets",
                name,
                {
                    "role": role,
                    "unit": unit,
                    "qc": qc,
                    "sha256": h,
                    "size_bytes": len(raw),
                    "format": "csv",
                    "storage": "workspace",
                    "source_ref": target.relative_to(self.base).as_posix(),
                    "status": "validated",
                    "data_kind": b.get("data_kind", "field"),
                },
            )
        return self.obj(oid)

    def asset_path(self, a):
        return safe_relative(
            ROOT / "handoff" if a["storage"] == "handoff" else self.base,
            a["source_ref"],
        )

    def gate(self, mid, operation="simulate"):
        m = self.obj(mid, "models")
        if m.get("scientific_type") == "s04_field_prior":
            from .field_review import gate

            return gate(self, m, operation)
        return {
            "model_id": mid,
            "data_kind": m["data_kind"],
            "stage": m["stage"],
            "ready": False,
            "field_ready": False,
            "synthetic_ready": m["stage"] == "synthetic_ready",
            "PV": None,
            "Tflow": None,
            "Tex": None,
            "WI": None,
            "blockers": [
                {
                    "code": k,
                    "reason": reason,
                    "required_input": reason,
                    "status": "missing_or_unreviewed",
                }
                for k, reason in FIELD_GAPS
            ],
        }
