"""One scientific subprocess per workspace at a time; SQLite persists requests and events."""

import collections, json, os, queue, shutil, subprocess, sys, threading, time
from pathlib import Path
import jsonschema
import psutil
from server.store import (
    ROOT,
    Fault,
    dumps,
    now,
    uid,
    sha,
    digest,
    safe_relative,
    jsonfile,
)

SCHEMAS = ROOT / "core/schemas"
REQUEST = json.loads(
    (SCHEMAS / "job_request.schema.json").read_text(encoding="utf-8-sig")
)
RESULT = json.loads(
    (SCHEMAS / "result_manifest.schema.json").read_text(encoding="utf-8-sig")
)
TERMINAL = {"succeeded", "failed", "cancelled", "blocked", "interrupted"}
RESERVED = {
    "parameterize": "需独立 PV/T/WI 标定资料和已验证的标定引擎",
    "refine_connectivity": "需注册新版本连通性修正引擎",
    "optimize": "需先注册目标函数、约束与求解插件",
    "physical_reduction": "缺少已验证的物理快速降阶引擎",
    "completion": "需独立井轨迹及完井证据",
    "field_simulation": "请选择已登记的英买工程正演版本",
    "field_history": "需现场观测、独立留出期与物理模型",
    "ai": "待注册 AI 引擎",
    "source_tracking": "需经验证的来源追踪或示踪结果",
}


def check_schema(data, schema):
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(data),
        key=lambda e: str(list(e.path)),
    )
    if errors:
        raise Fault(422, "SCHEMA", str(errors[0].message)[:500])


def submission_content(request):
    body = {key: value for key, value in request.items() if key != "job_id"}
    snapshot = body.get("reviewed_config")
    if body["engine_id"].startswith("seismic_nodsim.s03_") and snapshot:
        body["reviewed_config"] = {"sha256": snapshot["sha256"]}
    return dumps(body)


def stop_tree(pid, born=None):
    try:
        proc = psutil.Process(pid)
        if born and abs(proc.create_time() - born) > 0.1:
            return
        if "core.cli" not in proc.cmdline():
            return
        children = proc.children(recursive=True)
        for p in [*reversed(children), proc]:
            try:
                p.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(children + [proc], timeout=1.5)
        for p in alive:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass


class Supervisor:
    def __init__(self, store):
        self.s = store
        self.q = queue.Queue()
        self.lock = threading.RLock()
        self.shutdown = threading.Event()
        self._caps = None
        self.process = None
        with store.db() as c:
            stale = c.execute(
                "SELECT id,pid,pid_time FROM jobs WHERE status IN ('validating','running','cancel_requested')"
            ).fetchall()
            for row in stale:
                if row["pid"]:
                    stop_tree(row["pid"], row["pid_time"])
                c.execute(
                    "UPDATE jobs SET status='interrupted',phase='interrupted',finished_at=?,error=? WHERE id=?",
                    (now(), "上次服务停止，完整成果尚未提交。可重试。", row["id"]),
                )
                self._event(
                    c, row["id"], "recovery", "重启检测到未完成进程，记录中断。"
                )
            for row in c.execute(
                "SELECT id FROM jobs WHERE status='queued' ORDER BY created_at"
            ):
                self.q.put(row[0])
        self.thread = threading.Thread(
            target=self._loop, daemon=True, name="nodsim-worker"
        )
        self.thread.start()

    def caps(self):
        if self._caps is None:
            try:
                p = subprocess.run(
                    [
                        sys.executable,
                        "-X",
                        "utf8",
                        "-m",
                        "core.cli",
                        "capabilities",
                        "--json",
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=40,
                )
                if p.returncode:
                    raise ValueError(p.stderr[-500:])
                values = json.loads(p.stdout.lstrip("\ufeff"))
                items = (
                    values
                    if isinstance(values, list)
                    else values.get("capabilities", values.get("items", []))
                )
                if not items:
                    raise ValueError("能力表为空")
                self._caps = items
            except (ValueError, OSError, subprocess.TimeoutExpired) as e:
                raise Fault(503, "ENGINE_REGISTRY", "无法读取算法能力表：" + str(e))
        return self._caps

    def list_caps(self):
        items = list(self.caps())
        ops = {v["operation"] for v in items}
        return items + [
            {
                "engine_id": "reserved." + k,
                "operation": k,
                "version": "contract-1",
                "availability": "reserved",
                "reason": v,
                "supported_data_kinds": ["field"],
                "parameter_schema": {"type": "object"},
            }
            for k, v in RESERVED.items()
            if k not in ops
        ]

    def _event(self, c, jid, kind, message, payload=None):
        seq = c.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE job_id=?", (jid,)
        ).fetchone()[0]
        c.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?)",
            (jid, seq, now(), kind, str(message)[:8000], dumps(payload or {})),
        )

    def event(self, jid, kind, message, payload=None):
        with self.lock, self.s.db() as c:
            self._event(c, jid, kind, message, payload)

    def get(self, jid):
        with self.s.db() as c:
            r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not r:
            raise Fault(404, "JOB", "任务不存在")
        d = dict(r)
        d["job_id"] = d["id"]
        d["request"] = json.loads(d["request"])
        return d

    def jobs(self, pid):
        self.s.project(pid)
        with self.s.db() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT id,id AS job_id,project_id,model_id,operation,engine_id,status,phase,progress,created_at,started_at,finished_at,error,attempt,parent_job_id FROM jobs WHERE project_id=? ORDER BY created_at DESC LIMIT 500",
                    (pid,),
                )
            ]

    def events(self, jid, after=0):
        self.get(jid)
        with self.s.db() as c:
            return [
                {**dict(row), "body": json.loads(row["body"])}
                for row in c.execute(
                    "SELECT * FROM events WHERE job_id=? AND seq>? ORDER BY seq LIMIT 500",
                    (jid, after),
                )
            ]

    def submit(self, b, parent=None):
        pid = b.get("project_id", "yingmai")
        p = self.s.project(pid, True)
        op = b.get("operation")
        eid = b.get("engine_id")
        params = b.get("parameters", b.get("config", {}))
        mid = b.get("model_id") or b.get("model_version_id")
        sid = b.get("scenario_id")
        plan_id = b.get("simulation_plan_id")
        plan_reference = None
        if plan_id and (eid != "seismic_nodsim.s03_forward" or op != "simulate" or params or sid):
            raise Fault(422, "FORWARD_PLAN", "保存的正演方案只能单独用于通用黑油正演")
        kind = b.get("data_kind")
        if sid:
            self.s.obj(sid, "scenarios", pid)
        generic = isinstance(eid, str) and eid.startswith("seismic_nodsim.s03_")
        from core.registry import TN_FORWARD_ENGINE, RC_BUILDER, RC_PLANS, RC_ENGINES

        engineering = eid == TN_FORWARD_ENGINE
        rc = eid in RC_ENGINES
        if kind == "field" and not (engineering or rc):
            selected = mid or pid + "-static"
            self.s.obj(selected, "models", pid)
            review = self.s.gate(selected, op)
            if not review["ready"]:
                raise Fault(409, "FIELD_GATE", "所选模型不适用于此计算，请查看各项检查结果", review["blockers"])
            raise Fault(409, "FIELD_ENGINE", "请为该模型选择对应的计算引擎。")
        if op in RESERVED and not (generic and op == "parameterize"):
            blockers = self.s.gate(mid, op)["blockers"] if mid and self.s.obj(mid, "models", pid) else []
            raise Fault(409, "FIELD_GATE", RESERVED[op], blockers)
        options = [
            x
            for x in self.caps()
            if x["operation"] == op
            and (x["engine_id"] == eid if eid else not x["engine_id"].startswith("seismic_nodsim."))
        ]
        if not options:
            raise Fault(422, "ENGINE", "请选择已经注册的引擎和操作")
        if len(options) > 1:
            raise Fault(422, "ENGINE", "此操作有多个引擎，请指定 engine_id")
        engine = options[0]
        eid = engine["engine_id"]
        kinds = engine.get("supported_data_kinds", [])
        if engine["availability"] not in (
            "runnable_verified",
            "available",
            "reference_available",
            "runnable",
        ):
            raise Fault(
                409,
                "ENGINE_BLOCKED",
                engine.get("reason") or "引擎仅登记，当前不可执行",
            )
        requested_kind = kind or (kinds[0] if kinds else "real_index")
        mid = mid or pid + (
            "-synthetic" if requested_kind == "synthetic" else "-static"
        )
        model = self.s.obj(mid, "models", pid)
        project_workflow = generic and not eid.endswith("s03_build") and model.get("dataset") == "project_segy"
        if p["dataset"] != "yingmai" and not (rc or project_workflow):
            raise Fault(409, "NO_DATA", "模型未关联所选引擎所需的原始资料")
        kind = requested_kind if engineering or rc or (generic and model.get("scientific_type")) else model["data_kind"]
        if (
            (kind == "field" and not (engineering or rc))
            or kind not in kinds
            or kind != requested_kind
            or not model.get("dataset")
        ):
            raise Fault(
                409,
                "DOMAIN",
                "选择的模型、数据域与计算引擎不兼容",
                self.s.gate(mid)["blockers"],
            )
        # Built-in adapters resolve their own immutable inputs. New model records are not silently re-bound to a fixture.
        from server.scientific_models import binding, reviewed_config

        if rc:
            from server.rc_projects import bind_inputs, bind_plans

            if eid == RC_BUILDER:
                if mid != pid + "-rc-source":
                    raise Fault(422,"RC_INPUT","建网资料必须归属当前新区块")
                params = bind_inputs(self.s,pid,params)
            else:
                params = bind_plans(self.s,self,model,params)
            science_binding = None
        elif engineering:
            from server.field_review import engineering_binding

            science_binding = engineering_binding(self.s, model)
        elif generic:
            from server.s03_models import job_binding, validate_user_config, verify_input_sources

            science_binding = job_binding(self.s, model, eid)
            if plan_id:
                from server.forward_plans import resolve

                params, plan_reference = resolve(self.s, pid, model, plan_id)
            if not isinstance(params, dict):
                raise Fault(422, "CONFIG", "参数应为 JSON 对象")
            validate_user_config(model, eid, params)
            if "input_sources" in params:
                params = {**params, "input_sources": verify_input_sources(self.s, pid, params["input_sources"])}
        else:
            science_binding = binding(self.s, model, eid)
        if not rc and not model.get("scientific_type") and mid not in (pid + "-static", pid + "-synthetic"):
            raise Fault(
                409,
                "MODEL_BINDING",
                "该版本未绑定此适配器所需原始输入，请选基线或注册对应版本的适配器",
            )
        if not isinstance(params, dict):
            raise Fault(422, "CONFIG", "参数应为 JSON 对象")
        check_schema(params, engine.get("parameter_schema", {"type": "object"}))
        jid = uid("job")
        req = {
            "schema_version": "1.0",
            "job_id": jid,
            "project_id": pid,
            "model_version_id": mid,
            "engine_id": eid,
            "engine_version": str(engine["version"]),
            "operation": op,
            "data_kind": kind,
            "inputs": engine.get("inputs", []),
            "config": params,
            "resource_limits": {"max_threads": 2, "memory_mb": 6144},
        }
        if model.get("scientific_type") and not (generic or engineering or rc):
            req["reviewed_config"] = reviewed_config(self.s, model)
        user_snapshot = None
        if generic:
            config_id = uid("config-v2")
            pinned = {"kind": "s03_" + eid.split("s03_")[1], "data_kind": kind, "model_id": mid,
                      "inputs": engine.get("inputs", []), "parameters": params, "binding": science_binding}
            if plan_reference:
                pinned["simulation_plan"] = plan_reference
            config_hash = sha(dumps(pinned).encode())
            user_snapshot = {**pinned, "id": config_id, "project_id": pid, "created_at": now(),
                             "schema_version": "2.0-config", "name": eid, "revision": 1,
                             "parent_id": None, "config_hash": config_hash,
                             "gate": {"ready": True, "status": "ready", "blockers": [], "scope": kind}}
            req["reviewed_config"] = {"id": config_id, "sha256": config_hash}
        if science_binding:
            req["scientific_binding"] = science_binding
        if sid:
            req["scenario_id"] = sid
        check_schema(req, REQUEST)
        attempt = 1 + self.get(parent)["attempt"] if parent else 1
        if shutil.disk_usage(self.s.base).free < 512 * 1024**2:
            raise Fault(507, "DISK", "可用工作磁盘少于 512 MiB")
        with self.lock, self.s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            signature = submission_content(req)
            active = c.execute(
                """SELECT id,request FROM jobs WHERE project_id=? AND model_id=? AND engine_id=?
                   AND parent_job_id IS ? AND status IN ('queued','validating','running','cancel_requested')""",
                (pid, mid, eid, parent),
            )
            for previous in active:
                if submission_content(json.loads(previous["request"])) == signature:
                    return self.get(previous["id"])
            if (
                c.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[
                    0
                ]
                >= 20
            ):
                raise Fault(429, "QUEUE", "任务队列已满")
            if user_snapshot:
                c.execute("INSERT INTO v2_configs VALUES(?,?,?,?,?,?)", (user_snapshot["id"], pid,
                          user_snapshot["kind"], None, user_snapshot["created_at"], dumps(user_snapshot)))
            c.execute(
                "INSERT INTO jobs(id,project_id,model_id,operation,engine_id,status,phase,request,request_hash,created_at,parent_job_id,attempt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    jid,
                    pid,
                    mid,
                    op,
                    eid,
                    "queued",
                    "queued",
                    dumps(req),
                    sha(dumps(req).encode()),
                    now(),
                    parent,
                    attempt,
                ),
            )
            self._event(c, jid, "queued", "已登记输入、配置与引擎版本")
        self.q.put(jid)
        return self.get(jid)

    def retry(self, jid):
        j = self.get(jid)
        if j["status"] not in TERMINAL:
            raise Fault(409, "ACTIVE", "运行中的任务不能重试")
        request = j['request']
        if request['engine_id'] == 'seismic_nodsim.s03_forward' and request.get('reviewed_config'):
            with self.s.db() as conn:
                snapshot = conn.execute('SELECT payload FROM v2_configs WHERE id=? AND project_id=?',
                                        (request['reviewed_config']['id'], j['project_id'])).fetchone()
            reference = json.loads(snapshot[0]).get('simulation_plan') if snapshot else None
            if reference:
                from server.forward_plans import resolve

                model = self.s.obj(j['model_id'], 'models', j['project_id'])
                inputs, pin = resolve(self.s, j['project_id'], model, reference['id'])
                if pin != reference or inputs != request['config']:
                    raise Fault(409, 'FORWARD_PLAN', '重试配置与原方案快照不一致')
                request = {**request, 'config': {}, 'simulation_plan_id': reference['id']}
        return self.submit(request, jid)

    def cancel(self, jid):
        with self.lock:
            j = self.get(jid)
            self.s.project(j["project_id"], True)
            if j["status"] in TERMINAL:
                raise Fault(409, "TERMINAL", "任务已经结束")
            queued = j["status"] == "queued"
            state = "cancelled" if queued else "cancel_requested"
            with self.s.db() as c:
                c.execute(
                    "UPDATE jobs SET status=?,phase=?,finished_at=? WHERE id=?",
                    (state, state, now() if queued else None, jid),
                )
                self._event(c, jid, state, "用户请求取消")
        return self.get(jid)

    def _finish(self, jid, state, msg, code=None):
        with self.lock, self.s.db() as c:
            c.execute(
                "UPDATE jobs SET status=?,phase=?,finished_at=?,error=?,exit_code=?,pid=NULL,pid_time=NULL WHERE id=?",
                (state, state, now(), msg if state != "succeeded" else None, code, jid),
            )
            self._event(c, jid, state, msg)

    def _loop(self):
        while not self.shutdown.is_set():
            try:
                jid = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                self._run(jid)
            except Exception as e:
                self._finish(jid, "failed", f"{type(e).__name__}: {e}")
            finally:
                self.process = None
                self.q.task_done()

    def _run(self, jid):
        with self.lock:
            j = self.get(jid)
            if j["status"] != "queued":
                return
            with self.s.db() as c:
                c.execute(
                    "UPDATE jobs SET status='validating',phase='validating',started_at=? WHERE id=?",
                    (now(), jid),
                )
                self._event(c, jid, "validating", "核对契约及模型数据域")
        req = j["request"]
        folder = self.s.base / "runs" / jid
        folder.mkdir(parents=True, exist_ok=False)
        stage = folder / "staging"
        jsonfile(folder / "request.json", req)
        check_schema(req, REQUEST)
        args = [
            sys.executable,
            "-X",
            "utf8",
            "-u",
            "-m",
            "core.cli",
            "run",
            "--request",
            str(folder / "request.json"),
            "--out",
            str(stage),
        ]
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONUNBUFFERED="1",
            OMP_NUM_THREADS="2",
            OPENBLAS_NUM_THREADS="2",
            MKL_NUM_THREADS="2",
            PYTHONIOENCODING="utf-8",
        )
        with self.lock:
            if self.get(jid)["status"] == "cancel_requested":
                return self._finish(jid, "cancelled", "在启动前已取消")
            proc = subprocess.Popen(
                args,
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.process = proc
            born = psutil.Process(proc.pid).create_time()
            with self.s.db() as c:
                c.execute(
                    "UPDATE jobs SET status='running',phase='run',pid=?,pid_time=?,heartbeat_at=? WHERE id=?",
                    (proc.pid, born, now(), jid),
                )
                self._event(
                    c, jid, "started", "已启动独立计算进程 · " + req["engine_id"]
                )

        def read_output():
            with (folder / "worker.log").open("w", encoding="utf-8") as log:
                for line in proc.stdout:
                    line = line.strip()[:16000]
                    log.write(line + "\n")
                    log.flush()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except ValueError:
                        evt = {}
                    if not isinstance(evt, dict):
                        evt = {}
                    phase = evt.get("phase")
                    prog = evt.get("progress")
                    prog = (
                        prog
                        if isinstance(prog, (float, int)) and 0 <= prog <= 1
                        else None
                    )
                    with self.lock, self.s.db() as c:
                        if phase:
                            c.execute(
                                "UPDATE jobs SET phase=?,progress=? WHERE id=? AND status='running'",
                                (str(phase)[:100], prog, jid),
                            )
                        self._event(c, jid, "log", evt.get("message", line), evt)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        start = time.monotonic()
        peak = 0
        failure = None
        while proc.poll() is None:
            if self.shutdown.is_set() or self.get(jid)["status"] == "cancel_requested":
                stop_tree(proc.pid, born)
                break
            try:
                parent = psutil.Process(proc.pid)
                used = sum(
                    p.memory_info().rss
                    for p in [parent] + parent.children(recursive=True)
                )
                peak = max(peak, used)
                if (
                    used > req["resource_limits"]["memory_mb"] * 2**20
                    or time.monotonic() - start > 1800
                ):
                    failure = "超过内存或 30 分钟耗时预算"
                    stop_tree(proc.pid, born)
                    break
            except psutil.Error:
                pass
            with self.s.db() as c:
                c.execute("UPDATE jobs SET heartbeat_at=? WHERE id=?", (now(), jid))
            time.sleep(0.2)
        proc.wait()
        reader.join(5)
        proc.stdout.close()
        self.event(
            jid,
            "resources",
            "进程树采样",
            {"peak_rss_bytes": peak, "elapsed_s": time.monotonic() - start},
        )
        with self.lock:
            if self.shutdown.is_set() or self.get(jid)["status"] == "cancel_requested":
                return self._finish(
                    jid, "cancelled", "计算已停止，部分产物未发布", proc.returncode
                )
            if failure:
                return self._finish(jid, "failed", failure, proc.returncode)
            manifest_file = stage / "result_manifest.json"
            if not manifest_file.is_file():
                return self._finish(
                    jid,
                    "failed",
                    f"引擎退出 {proc.returncode}，缺少结果清单；详见任务日志",
                    proc.returncode,
                )
            m = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
            check_schema(m, RESULT)
            if any(
                m.get(k) != req[k]
                for k in ("job_id", "operation", "data_kind", "engine_version")
            ):
                raise ValueError("结果清单与任务上下文不一致")
            if proc.returncode or m["status"] != "succeeded":
                return self._finish(
                    jid,
                    "blocked" if m["status"] == "blocked" else "failed",
                    str(m.get("error") or m.get("blockers") or proc.returncode)[:2000],
                    proc.returncode,
                )
            if not m["artifacts"]:
                raise ValueError("结果清单无产物")
            for a in m["artifacts"]:
                p = safe_relative(stage, a["relative_path"])
                if (
                    not p.is_file()
                    or a["size_bytes"] != p.stat().st_size
                    or digest(p) != a["sha256"]
                ):
                    raise ValueError("产物校验失败 " + a["relative_path"])
            published = folder / "published"
            if published.exists():
                raise Fault(
                    409, "PUBLISH_COLLISION", "发布目录已存在，任务产物仍在暂存区"
                )
            os.replace(stage, published)
            with self.s.db() as c:
                registered = {}
                for a in m["artifacts"]:
                    artifact_id = uid("artifact")
                    registered[a["role"]] = {**a, "artifact_id": artifact_id}
                    c.execute(
                        "INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            artifact_id,
                            j["project_id"],
                            jid,
                            j["model_id"],
                            a["role"],
                            a["relative_path"],
                            a["sha256"],
                            a["size_bytes"],
                            dumps(a),
                            now(),
                        ),
                    )
                if req["engine_id"] == "seismic_nodsim.rc_builder":
                    from server.rc_projects import publish_network

                    publish_network(self.s,c,j,req,published,registered)
                elif req["engine_id"].startswith("seismic_nodsim.s03_"):
                    from server.s03_models import register

                    register(self.s, c, j, req, published, registered)
                elif req["engine_id"] in ("seismic_nodsim.builder48", "seismic_nodsim.history96"):
                    from server.scientific_models import register

                    register(self.s, c, j, req, published, registered)
                elif req["operation"] in ("build_network", "reduce_network"):
                    self.s._obj(
                        c,
                        j["project_id"],
                        "models",
                        req["engine_id"] + " · " + jid[-6:],
                        {
                            "data_kind": req["data_kind"],
                            "stage": m["model_stage"],
                            "version": self.s.obj(j["model_id"], "models")["version"]
                            + 1,
                            "parent_id": j["model_id"],
                            "source_job_id": jid,
                            "artifact_manifest": f"/api/v1/jobs/{jid}/manifest",
                            "coordinate_domain": "native_index",
                            "dataset": None,
                        },
                    )
                c.execute(
                    "UPDATE jobs SET status='succeeded',phase='complete',progress=1,exit_code=0,finished_at=?,pid=NULL,pid_time=NULL WHERE id=?",
                    (now(), jid),
                )
                self._event(
                    c, jid, "succeeded", "产物大小、SHA-256、数据域与清单均已核验"
                )

    def artifacts(self, pid=None, jid=None):
        with self.s.db() as c:
            col, val = ("job_id", jid) if jid else ("project_id", pid)
            rows = c.execute(
                f"SELECT * FROM artifacts WHERE {col}=? ORDER BY created_at DESC",
                (val,),
            ).fetchall()
        return [
            {
                **dict(r),
                **json.loads(r["metadata"]),
                "download_url": "/api/v1/artifacts/" + r["id"] + "/download",
            }
            for r in rows
        ]

    def artifact(self, aid):
        with self.s.db() as c:
            r = c.execute("SELECT * FROM artifacts WHERE id=?", (aid,)).fetchone()
        if r is None:
            raise Fault(404, "ARTIFACT", "产物不存在")
        return dict(r), safe_relative(
            self.s.base / "runs" / r["job_id"] / "published", r["path"]
        )

    def close(self):
        self.shutdown.set()
        self.thread.join(7)
