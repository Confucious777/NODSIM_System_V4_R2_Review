"""Local v1 HTTP API and offline web assets. Start with python -m server.app."""

import argparse, csv, gzip, secrets, io, json, mimetypes, os, re, shutil, socket, sys, tempfile, threading, time, urllib.parse, uuid, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from server.store import (
    ROOT,
    DEFAULT_STATE,
    Store,
    Fault,
    dumps,
    safe_relative,
    now,
    digest,
)
from server.qc import SCHEMAS
from server.platform_v2 import SOFTWARE_VERSION, V2Platform, WORKFLOW_SCHEMA
from server.model_edits import ModelEdits, openapi as edit_openapi
from server.workflows_v2 import WorkflowsV2
from worker.supervisor import Supervisor, REQUEST, RESULT

PROJECT_OBJECTS = {"scopes", "models", "assets", "scenarios", "configs", "decisions"}
DATA_PATHS = "catalog scene volume-preview nodes edges node edge vtp slice histogram point voxel contact dynamic series measurements sources export attribute compare face model ownership".split()


def jsonbytes(v):
    return json.dumps(
        v, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def openapi():
    paths = {}

    def add(path, verbs, summary, keys=""):
        for verb in verbs.split():
            args = [
                {
                    "name": part,
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string"},
                }
                for part in re.findall(r"\{(\w+)\}", path)
            ] + [
                {
                    "name": part,
                    "in": "query",
                    "required": False,
                    "schema": {"type": "string"},
                }
                for part in keys.split()
            ]
            spec = {
                "summary": summary,
                "parameters": args,
                "responses": {
                    "202" if path == "/jobs" and verb == "post" else "200": {
                        "description": "成功，文件接口返回二进制，列表返回 items"
                    },
                    "409": {"description": "模型或计算配置与任务不匹配"},
                    "422": {"description": "输入校验失败"},
                },
            }
            if verb in ("post", "patch"):
                spec["requestBody"] = {
                    "required": False,
                    "content": {"application/json": {"schema": {"type": "object"}}},
                }
            paths.setdefault(path, {})[verb] = spec

    add("/health", "get", "本机运行状态")
    add("/s03/physics-example", "get", "明确标记的合成物性样例")
    add("/s03/plan-properties", "get", "读取冻结正演方案的物性分区与曲线", "project_id model_id plan_id group")
    add("/s03/initial-state", "get", "预览冻结正演方案的求解器初态", "project_id model_id plan_id field")
    add("/s03/history-preflight", "post", "核验历史拟合的观测、参数组与计算设置")
    add("/s03/forward-preflight", "post", "使用黑油求解器核验正演输入")
    add("/s03/table-preview", "post", "按所选模型解析工程 CSV")
    add("/capabilities", "get", "V1 兼容引擎注册契约")
    add("/v2/capabilities", "get", "V2 平台和算法适配登记")
    add("/v2/config-schema", "get", "V2 配置类型及参数约束")
    add("/models/{id}/references", "get", "读取模型版本的项目引用", "project_id offset limit")
    add("/projects/{id}/v2-configs", "get post", "新增或查询不可变 V2 配置", "kind")
    add("/projects/{id}/v2-configs/{config_id}", "get", "V2 配置详情")
    add("/projects/{id}/v2-export", "get", "导出 V2 配置、工作流、模型快照与项目资料")
    add("/workflows", "get post", "项目计算准备工作流", "project_id")
    paths["/workflows"]["post"]["requestBody"] = {
        "required": True,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/WorkflowRequest"}
            }
        },
    }
    add("/workflows/templates", "get", "工作流节点模板")
    add("/workflows/{id}", "get", "工作流详情、阶段和尝试", "project_id")
    add("/workflows/{id}/events", "get", "工作流事件", "project_id after_seq limit")
    for suffix in ("results", "export"):
        add("/workflows/{id}/" + suffix, "get", "工作流成果与快照", "project_id")
    for suffix in ("cancel", "resume"):
        add(
            "/workflows/{id}/" + suffix,
            "post",
            "取消工作流或重试未完成阶段",
            "project_id",
        )
    add(
        "/workflows/{id}/artifacts/{artifact_id}/download",
        "get",
        "下载已校验的阶段成果",
        "project_id",
    )
    edit_openapi(add)

    add("/projects", "get post", "项目与样例导入")
    add("/projects/import", "post", "从导出 ZIP 导入独立项目")
    paths["/projects/import"]["post"]["requestBody"] = {
        "required": True,
        "content": {
            "application/zip": {"schema": {"type": "string", "format": "binary"}}
        },
    }

    add("/projects/{id}", "get patch", "详情及归档")
    for key in sorted(PROJECT_OBJECTS):
        add("/projects/{id}/" + key, "get post", "项目 " + key)
    for key in ("manifest", "gate"):
        add("/models/{id}/" + key, "get", "模型 " + key)
    add("/assets/{id}/validate", "post", "复核字节数、摘要及来源")
    add("/assets/{id}/download", "get", "登记原件")
    add("/engineering/templates", "get", "工程表头与单位")
    add("/engineering/templates/{role}", "get", "工程 CSV 表头模板")
    add("/projects/{id}/export", "get", "项目快照 ZIP")
    add("/projects/{id}/results", "get", "不可变产物")
    add("/jobs", "get post", "查询或提交白名单任务", "project_id")
    add("/jobs/{id}", "get", "任务细节")
    add("/models/{id}/paths", "get", "登记的井间路径和源片区映射", "project_id")
    add("/models/{id}/path-geometry", "get", "真实通道体素及原生投影", "project_id plane selection representation")
    add("/models/{id}/path-wells", "get", "井间路径所涉井的登记轨迹", "project_id selection")
    add("/models/{id}/path-attribute", "get", "真实路径逐顶点地震原始属性", "project_id path_id attr")
    add("/models/{id}/path-vtp", "get", "真实路径和通道原生几何导出", "project_id selection channel background network")
    add("/models/{id}/scientific", "get", "名义米制科学模型及对象", "project_id id")
    add("/models/{id}/field-files/{role}", "get", "已校验的现场物理先验资料", "project_id")
    add("/projects/{id}/seismic-upload", "post", "登记新区块原始二进制和井表", "role name")
    add("/projects/{id}/seismic-build", "post", "从已登记的 SEG-Y 和井资料提交 Builder")
    add("/models/{id}/attribute", "get", "读取新区块属性缓存切片", "project_id role axis index")
    add("/models/{id}/restarts", "get", "列出模型可用的历史截止状态", "project_id")
    add("/projects/{id}/forecast-scenarios", "post", "写入开发方案的新版本")
    for x in ("events", "manifest", "artifacts", "view"):
        keys = "after_seq" if x == "events" else "scientific project_id well field step" if x == "view" else ""
        add("/jobs/{id}/" + x, "get", "任务 " + x, keys)
    for x in ("cancel", "retry"):
        add("/jobs/{id}/" + x, "post", "任务 " + x)
    add("/artifacts/{id}/download", "get", "带摘要的文件下载")
    add("/openapi.json", "get", "OpenAPI 描述")
    add("/workspace-schemas", "get", "请求与产物 JSON Schema")
    for x in DATA_PATHS:
        add(
            "/data/" + x,
            "get",
            "科学数据 " + x,
            (
                "project_id model roi attr index id kind axis step case node limit"
                if x != "catalog"
                else "project_id"
            ),
        )
    return {
        "openapi": "3.1.0",
        "info": {"title": "NODSIM V2.0 计算准备平台", "version": SOFTWARE_VERSION},
        "servers": [{"url": "/api/v1"}],
        "paths": paths,
        "components": {
            "schemas": {
                "CoreRequest": REQUEST,
                "CoreResult": RESULT,
                "WorkflowRequest": WORKFLOW_SCHEMA,
            }
        },
    }


class File:
    def __init__(self, path, name=None, remove=False):
        self.path = Path(path)
        self.name = name or self.path.name
        self.remove = remove


class Raw:
    def __init__(self, data, mime, filename=None):
        self.data = data
        self.mime = mime
        self.filename = filename


class Application:
    def __init__(self, workspace):
        self.s = Store(workspace)
        self.v2 = V2Platform(self.s)
        self.edits = ModelEdits(self.s)
        self.workflows = WorkflowsV2(self.s)
        try:
            self.worker = Supervisor(self.s)
            with self.s.db() as conn:
                conn.execute("PRAGMA user_version=2")
        except BaseException:
            self.workflows.close()
            raise
        self.started = time.monotonic()

    def export(self, pid):
        p = self.s.project(pid)
        groups = {k: self.s.list_objects(pid, k) for k in sorted(PROJECT_OBJECTS)}
        jobs = [self.worker.get(j["id"]) for j in self.worker.jobs(pid)]
        artifacts = self.worker.artifacts(pid=pid)
        folder = self.s.base / "exports"
        folder.mkdir(exist_ok=True)
        fd, file = tempfile.mkstemp(suffix=".zip", dir=folder)
        os.close(fd)
        out = Path(file)
        try:
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                z.writestr("project.json", jsonbytes(p))
                z.writestr("registry.json", jsonbytes(groups))
                z.writestr("jobs.json", jsonbytes(jobs))
                z.writestr("artifacts.json", jsonbytes(artifacts))
                z.writestr(
                    "report.md",
                    f"# {p['name']}\n\n导出时间 {now()}\n\n模型版本 {len(groups['models'])} 个，任务 {len(jobs)} 个，已登记产物 {len(artifacts)} 个。\n\n参考包保留相对路径与 SHA-256。工程上传资料和发布成果随包保存。计算条件及所用资料见 gate.json。\n",
                )
                z.writestr(
                    "gate.json",
                    jsonbytes([self.s.gate(m["id"]) for m in groups["models"]]),
                )
                for a in groups["assets"]:
                    if a["storage"] == "workspace":
                        z.write(self.s.asset_path(a), "assets/" + a["id"] + ".csv")
                for j in jobs:
                    d = self.s.base / "runs" / j["id"]
                    stem = "runs/" + j["id"] + "/"
                    for n in (
                        "request.json",
                        "worker.log",
                        "published/result_manifest.json",
                    ):
                        if (d / n).is_file():
                            z.write(d / n, stem + n)
                for a in artifacts:
                    z.write(
                        self.worker.artifact(a["id"])[1],
                        "runs/" + a["job_id"] + "/published/" + a["relative_path"],
                    )
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        return File(out, pid + "-export.zip", True)

    def close(self):
        self.workflows.close()
        self.worker.close()

    def export_v2(self, pid):
        self.s.project(pid)
        prior = self.export(pid).path
        fd, fn = tempfile.mkstemp(suffix=".zip", dir=prior.parent)
        os.close(fd)
        out = Path(fn)
        try:
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                z.writestr(
                    "export.json",
                    jsonbytes(
                        {
                            "schema_version": "2.0-project-export",
                            "project_id": pid,
                            "software_version": SOFTWARE_VERSION,
                            "created_at": now(),
                            "usage": "scientific archive; restore from a workspace backup",
                        }
                    ),
                )
                z.write(prior, "v1-project.zip")
                z.writestr("configurations.json", jsonbytes(self.v2.list(pid)))
                z.writestr(
                    "workflows.json", jsonbytes(self.workflows.project_export(pid))
                )
                for name, packet in self.edits.export_members(pid).items():
                    z.writestr(name, packet)
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        finally:
            prior.unlink(missing_ok=True)
        return File(out, pid + "-v2-archive.zip", True)

    def dispatch(self, method, path, q, b):
        if method == "POST" and path == "/system/stop":
            if not secrets.compare_digest(str(b.get("key", "")), self.control_key):
                raise Fault(403, "CONTROL", "启动实例凭证不匹配")
            threading.Thread(target=self.stop_server, daemon=True).start()
            return {"stopping": True}
        for subsystem in (self.v2, self.edits, self.workflows):
            value = subsystem.dispatch(method, path, q, b)
            if value is not None:
                if isinstance(value, tuple):
                    return Raw(*value, filename="workflow-result.json")
                return value
        s = self.s
        w = self.worker
        parts = path.strip("/").split("/")
        pid = q.get("project_id", "yingmai")
        if method == "GET":
            if path == "/s03/physics-example":
                sample = ROOT / "core/seismic_nodsim/examples/blackoil60/parameters.json"
                return {"parameters": json.loads(sample.read_text(encoding="utf-8-sig"))}
            if path == "/health":
                return {
                    "system": "NODSIM",
                    "version": SOFTWARE_VERSION,
                    "schema_version": "1.0",
                    "workflow_schema_version": "2.0-workflow",
                    "status": "ok",
                    "uptime_s": round(time.monotonic() - self.started, 2),
                    "worker": "isolated-subprocess",
                    "integration_revision": "V2.0-RC",
                    "workspace": str(s.base),
                    "project_root": str(ROOT),
                    "pid": os.getpid(),
                    "python": sys.version.split()[0],
                    "core_engines": {x["engine_id"]: {"version": x["version"], "availability": x["availability"]}
                                     for x in w.caps() if x["engine_id"].startswith("seismic_nodsim.")},
                    "local_time": now(),
                }
            if path == "/openapi.json":
                return openapi()
            if path == "/s03/plan-properties":
                from .forward_plans import plan_properties

                return plan_properties(s, q)
            if path == "/s03/initial-state":
                from .forward_plans import initial_state

                return initial_state(s, q)
            if path == "/workspace-schemas":
                return {"request": REQUEST, "result": RESULT}
            if path == "/engineering/templates":
                return {
                    "items": [
                        {"role": k, "columns": f.split(), "units": u}
                        for k, (f, u) in SCHEMAS.items()
                    ]
                }
            if (
                parts[:2] == ["engineering", "templates"]
                and len(parts) == 3
                and parts[2] in SCHEMAS
            ):
                return Raw(
                    ("\ufeff" + SCHEMAS[parts[2]][0].replace(" ", ",") + "\r\n").encode(
                        "utf-8"
                    ),
                    "text/csv; charset=utf-8",
                    parts[2] + ".csv",
                )
            if path == "/capabilities":
                return {"items": w.list_caps()}
            if path == "/projects":
                return {"items": s.projects()}
            if parts[0] == "projects" and len(parts) >= 2:
                pid = parts[1]
                s.project(pid)
                if len(parts) == 2:
                    return s.project(pid)
                if len(parts) == 3:
                    if parts[2] in PROJECT_OBJECTS:
                        items = s.list_objects(pid, parts[2])
                        if parts[2] == "models":
                            items = [item for item in items if not item.get("internal_only")]
                        return {"items": items}
                    if parts[2] == "results":
                        return {"items": w.artifacts(pid=pid)}
                    if parts[2] == "export":
                        return self.export(pid)
                    if parts[2] == "v2-export":
                        return self.export_v2(pid)
            if len(parts) == 3 and parts[0] == "models":
                if parts[2] == "attribute":
                    import numpy as np
                    from .scientific_models import artifact_path

                    model = s.obj(parts[1], "models", pid)
                    role = q.get("role", "fracture")
                    if model.get("dataset") != "project_segy" or role not in ("cavity","vug","fracture","fault"):
                        raise Fault(422,"RC_ATTRIBUTE","请选择当前模型的地震属性")
                    file = artifact_path(s,model,"cache_"+role)
                    cube = np.load(file,mmap_mode="r",allow_pickle=False)
                    axis = int(q.get("axis",2))
                    if axis not in (0,1,2):
                        raise Fault(422,"RC_ATTRIBUTE","剖面方向无效")
                    position = int(q.get("index",cube.shape[axis]//2))
                    if not 0 <= position < cube.shape[axis]:
                        raise Fault(422,"RC_ATTRIBUTE","剖面位置超出属性缓存")
                    view = cube[tuple(position if k==axis else slice(None) for k in range(3))]
                    step = max(1,(max(view.shape)+255)//256)
                    return {"shape":cube.shape,"position":position,"stride":step,"values":view[::step,::step].tolist()}
                if parts[2] == "restarts":
                    from .rc_projects import restart_options

                    return {"items":restart_options(s,w,pid,parts[1])}
                if parts[2] == "gate":
                    return s.gate(parts[1], q.get("operation", "simulate"))
                if parts[2] == "path-attribute":
                    from .path_attribute import path_attribute

                    return path_attribute(s, pid, parts[1], q)
                if parts[2] == "path-wells":
                    from .path_wells import path_wells

                    return path_wells(s, pid, parts[1], q)
                if parts[2] == "path-vtp":
                    from .path_vtp import VTK_MIME, export_paths

                    return Raw(export_paths(s, pid, parts[1], q), VTK_MIME, parts[1] + "-paths.vtp")
                if parts[2] == "path-geometry":
                    from .path_geometry import geometry_result

                    return geometry_result(s, pid, parts[1], q)
                if parts[2] == "paths":
                    from .path_results import path_result

                    return path_result(s, pid, parts[1])
                if parts[2] == "references":
                    from .model_references import model_references

                    return model_references(s, parts[1], q)
                if parts[2] == "manifest":
                    return s.obj(parts[1], "models")
                if parts[2] == "research":
                    model = s.obj(parts[1], "models", pid)
                    from .store import safe_relative

                    report = safe_relative(s.base / "field-research", model["id"] + "/summary.json")
                    if not report.is_file():
                        return {"available": False}
                    data = json.loads(report.read_text(encoding="utf8"))
                    job = w.get(data["job_id"])
                    if job["model_id"] != model["id"] or job["status"] != "succeeded":
                        raise Fault(409, "SCIENTIFIC_VIEW", "研究成果与计算版本不一致")
                    return {"available": True, **data}
            if len(parts) == 4 and parts[0] == "models" and parts[2] == "field-files":
                from .field_review import artifact_path

                model = s.obj(parts[1], "models", pid)
                return File(artifact_path(s, model, parts[3]))
            if len(parts) == 3 and parts[0] == "models" and parts[2] == "scientific":
                from .scientific_view import model_view

                return model_view(s, parts[1], q)
            if parts[0] == "jobs":
                if len(parts) == 1:
                    return {"items": w.jobs(pid)}
                if len(parts) == 2:
                    return w.get(parts[1])
                if len(parts) == 3:
                    jid = parts[1]
                    j = w.get(jid)
                    if parts[2] == "view":
                        from .result_view import result_view

                        return result_view(self, jid, q)
                    if parts[2] == "events":
                        return {"items": w.events(jid, int(q.get("after_seq", 0)))}
                    if parts[2] == "artifacts":
                        return {"items": w.artifacts(jid=jid)}
                    if parts[2] == "manifest":
                        if j["status"] != "succeeded":
                            raise Fault(409, "UNPUBLISHED", "任务尚无已发布成果")
                        return json.loads(
                            (
                                s.base / "runs" / jid / "published/result_manifest.json"
                            ).read_text(encoding="utf-8-sig")
                        )
            if len(parts) == 3 and parts[0] == "assets" and parts[2] == "download":
                a = s.obj(parts[1], "assets")
                return File(s.asset_path(a), a["name"])
            if len(parts) == 3 and parts[0] == "artifacts" and parts[2] == "download":
                record, file = w.artifact(parts[1])
                if "project_id" in q and record["project_id"] != pid:
                    raise Fault(404, "ARTIFACT", "当前项目未登记此成果")
                preview = q.get("preview") == "1"
                if preview and record["size_bytes"] > 128 * 1024:
                    raise Fault(422, "ARTIFACT_PREVIEW", "预览文件超过 128 KiB")
                if preview or q.get("verify") == "1":
                    if not file.is_file() or file.stat().st_size != record["size_bytes"] or digest(file) != record["sha256"]:
                        raise Fault(409, "ARTIFACT", "登记成果文件核验失败")
                return File(file)
            if parts[0] == "data":
                project = s.project(pid)
                if project["dataset"] != "yingmai":
                    raise Fault(409, "NO_DATA", "当前项目还没有可浏览的科学数据集")
                if q.get("model_version_id"):
                    m = s.obj(q["model_version_id"], "models", pid)
                    if m.get("source_job_id"):
                        raise Fault(
                            409,
                            "VERSION",
                            "该计算版本的数组见成果清单；基线工作台按其原始模型键查询",
                        )
                from datahub.api import dispatch

                try:
                    v = self.edits.scene_dispatch(path, q)
                    if v is None:
                        v = dispatch(path, q)
                except KeyError as e:
                    raise Fault(404, "DATA", "数据键或资源不存在：" + str(e)) from e
                except (ValueError, IndexError) as e:
                    raise Fault(422, "DATA_QUERY", str(e)) from e
                if path == "/data/scene" and q.get("format") == "ndg1":
                    from .wire import encode_scene, MIME

                    return Raw(encode_scene(v), MIME)
                if isinstance(v, tuple):
                    return Raw(*v)
                return v
        if method == "PATCH" and parts[0] == "projects" and len(parts) == 2:
            return s.update_project(parts[1], b)
        if method == "POST":
            if path == "/s03/history-preflight":
                from .history_review import history_preflight

                return history_preflight(s, b)
            if path == "/s03/forward-preflight":
                from .forward_plans import check

                return check(s, b)
            if path == "/s03/table-preview":
                from .s03_tables import preview

                return preview(s, b)
            if path == "/projects/import":
                from .transfer import import_project

                return import_project(self, b)
            if path == "/projects":
                return s.new_project(b)
            if len(parts) == 3 and parts[0] == "projects":
                if parts[2] == "seismic-build":
                    from .rc_projects import project_settings
                    from core.registry import RC_BUILDER

                    return w.submit({"project_id":parts[1],"model_id":project_settings(s,parts[1]),"operation":"build_network",
                                     "engine_id":RC_BUILDER,"data_kind":"real_index","parameters":b})
                if parts[2] == "forecast-scenarios":
                    from .rc_projects import save_scenario

                    return save_scenario(s,w,parts[1],b)
                if parts[2] == "assets":
                    return s.add_asset(parts[1], b)
                if parts[2] in PROJECT_OBJECTS:
                    return s.add_object(parts[1], parts[2], b)
            if parts[0] == "assets" and len(parts) == 3 and parts[2] == "validate":
                a = s.obj(parts[1], "assets")
                actual = digest(s.asset_path(a))
                return {
                    "id": a["id"],
                    "sha256": actual,
                    "valid": actual == a["sha256"],
                    "qc": a.get("qc"),
                }
            if path == "/jobs":
                return w.submit(b)
            if len(parts) == 3 and parts[0] == "jobs":
                if parts[2] == "cancel":
                    return w.cancel(parts[1])
                if parts[2] == "retry":
                    return w.retry(parts[1])
        raise Fault(404, "ROUTE", "接口不存在")


class Handler(BaseHTTPRequestHandler):
    server_version = "NODSIM/2.0"
    protocol_version = "HTTP/1.1"

    def _send(self, status, raw, typ, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", typ)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-ID", self.rid)
        if filename:
            self.send_header(
                "Content-Disposition",
                "attachment; filename*=UTF-8''" + urllib.parse.quote(filename, safe=""),
            )
        if isinstance(raw, File):
            size = raw.path.stat().st_size
        else:
            if (
                len(raw) > 10000
                and "gzip" in self.headers.get("Accept-Encoding", "")
                and ("json" in typ or "javascript" in typ)
            ):
                raw = gzip.compress(raw, compresslevel=2)
                self.send_header("Content-Encoding", "gzip")
            size = len(raw)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        if isinstance(raw, File):
            try:
                if self.command != "HEAD":
                    with raw.path.open("rb") as f:
                        shutil.copyfileobj(f, self.wfile, 1024 * 256)
            finally:
                if raw.remove:
                    raw.path.unlink(missing_ok=True)
        elif self.command != "HEAD":
            self.wfile.write(raw)

    def handle_api(self):
        self.rid = uuid.uuid4().hex
        req = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(req.path)
        q = {
            k: v[-1]
            for k, v in urllib.parse.parse_qs(req.query, keep_blank_values=True).items()
        }
        method = "GET" if self.command == "HEAD" else self.command
        try:
            host = self.headers.get("Host", "")
            allowed = {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }
            if host not in allowed:
                raise Fault(403, "HOST", "只接受本机主机名")
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + a for a in allowed}:
                raise Fault(403, "ORIGIN", "需要同源访问")
            if self.headers.get("Sec-Fetch-Site") == "cross-site" and method not in (
                "GET",
                "HEAD",
            ):
                raise Fault(403, "ORIGIN", "跨站写入已拒绝")
            if method in ("POST", "PATCH"):
                n = int(self.headers.get("Content-Length", "0"))
                upload = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9-]+)/seismic-upload",path)
                if method == "POST" and upload:
                    from .rc_projects import upload as put_file

                    if self.headers.get_content_type() != "application/octet-stream":
                        raise Fault(415,"MIME","请上传原始文件")
                    v = put_file(self.server.app.s,upload.group(1),q.get("role"),q.get("name"),n,self.rfile)
                    return self._send(200,jsonbytes(v),"application/json; charset=utf-8")
                archive_import = path == "/api/v1/projects/import" and method == "POST"
                budget = (64 if archive_import else 6) * 1024**2
                if not 0 <= n <= budget:
                    raise Fault(413, "SIZE", "请求体超过此接口的大小预算")
                if archive_import:
                    if self.headers.get_content_type() != "application/zip":
                        raise Fault(415, "MIME", "项目导入需要 ZIP 文件")
                    b = self.rfile.read(n)
                else:
                    if n and self.headers.get_content_type() != "application/json":
                        raise Fault(415, "MIME", "写入需 JSON 内容")
                    b = json.loads(self.rfile.read(n).decode("utf-8-sig")) if n else {}
                    if not isinstance(b, dict):
                        raise Fault(422, "JSON", "请求应为 JSON 对象")
            else:
                b = {}
            if path.startswith("/api/v1/"):
                sub = path[7:]
                v = self.server.app.dispatch(method, sub, q, b)
                if isinstance(v, Raw):
                    self._send(200, v.data, v.mime, v.filename)
                elif isinstance(v, File):
                    self._send(200, v, "application/octet-stream", v.name)
                else:
                    if isinstance(v, dict):
                        v = {**v, "request_id": self.rid}
                    accepted = method == "POST" and (
                        sub in ("/jobs", "/workflows")
                        or sub.endswith("/retry")
                        or sub.endswith("/resume")
                    )
                    self._send(
                        202 if accepted else 200,
                        jsonbytes(v),
                        "application/json; charset=utf-8",
                    )
            elif method == "GET":
                if path == "/assets/vendor/plotly.min.js":
                    import plotly

                    script = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"
                    self._send(200, File(script), "application/javascript; charset=utf-8")
                    return
                if path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                f = safe_relative(
                    ROOT / "web", "index.html" if path == "/" else path[1:]
                )
                ext = f.suffix.lower()
                if (
                    ext
                    not in (".html", ".css", ".js", ".svg", ".png", ".woff2", ".ico")
                    or not f.is_file()
                ):
                    raise Fault(404, "FILE", "页面文件不存在")
                self._send(
                    200,
                    f.read_bytes(),
                    {
                        ".js": "text/javascript; charset=utf-8",
                        ".css": "text/css; charset=utf-8",
                        ".html": "text/html; charset=utf-8",
                    }.get(
                        ext,
                        mimetypes.guess_type(f.name)[0] or "application/octet-stream",
                    ),
                )
            else:
                raise Fault(404, "ROUTE", "接口不存在")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            if isinstance(
                e, (ValueError, TypeError, UnicodeDecodeError)
            ) and not isinstance(e, Fault):
                e = Fault(422, "INPUT", str(e)[:250])
            if not isinstance(e, Fault):
                import traceback

                traceback.print_exc()
                e = Fault(500, "INTERNAL", "服务处理失败，请核对本机服务日志")
            try:
                self._send(
                    e.status,
                    jsonbytes(
                        {
                            "request_id": self.rid,
                            "code": e.code,
                            "message": str(e),
                            "details": {},
                            "blockers": e.blockers,
                        }
                    ),
                    "application/json; charset=utf-8",
                )
            except OSError:
                pass

    do_GET = do_POST = do_PATCH = do_HEAD = handle_api

    def log_message(self, fmt, *args):
        if args and len(args) > 1 and str(args[1]).startswith("5"):
            super().log_message(fmt, *args)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # A browser can discard a keep-alive connection on navigation before
        # the request line for the next HTTP exchange has arrived.
        if isinstance(
            sys.exc_info()[1],
            (ConnectionResetError, ConnectionAbortedError, BrokenPipeError),
        ):
            return
        return super().handle_error(request, client_address)

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, default=8831)
    a.add_argument("--workspace", type=Path, default=DEFAULT_STATE)
    args = a.parse_args()
    with LocalServer(("127.0.0.1", args.port), Handler) as srv:
        srv.app = Application(args.workspace)
        srv.app.stop_server = srv.shutdown
        srv.app.control_key = secrets.token_urlsafe(32)
        control = srv.app.s.base / "instance.json"
        control.write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "port": srv.server_port,
                    "key": srv.app.control_key,
                    "root": str(ROOT),
                }
            ),
            encoding="utf-8",
        )
        print(f"NODSIM 2.0 · http://127.0.0.1:{srv.server_port}/", flush=True)
        try:
            srv.serve_forever()
        finally:
            srv.app.close()
            control.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
