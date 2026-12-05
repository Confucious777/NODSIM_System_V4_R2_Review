"""Persistent DAG scheduler and API for V2 workflows."""

import contextlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time

from .store import ROOT, Fault, dumps, now, safe_relative, sha, uid
from .workflow_v2_contract import (
    ID,
    QC_ENGINE,
    RESERVED_REASON,
    SCHEMA,
    VERSION,
    hash_json,
    matches,
    require,
    templates,
    validate,
    verify_catalog_snapshot,
)
from .workflow_v2_db import CURRENT, DDL

LOG = logging.getLogger(__name__)
ACTIVE = ("queued", "running", "cancelling")
WORKER_TIMEOUT = 600
REPORT_LIMIT = 1024**2


def issue(code, reason, **fields):
    return {"code": code, "reason": reason, **fields}


def unpack(row, *keys):
    obj = dict(row)
    for key in keys:
        obj[key] = json.loads(obj[key]) if obj[key] is not None else None
    return obj


def take_lock(path):
    """The process holding this OS lock owns recovery and scheduling for this Store."""
    file = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        file.close()
        raise Fault(503, "WORKFLOW_OWNER", "此工作区已有工作流调度服务") from exc
    return file


class WorkflowsV2:
    def __init__(self, store):
        self.store = store
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._close_lock = threading.Lock()
        self._lease = take_lock(store.base / "workflow-v2.lock")
        try:
            with store.db() as c:
                c.executescript(DDL)
            self._recover()
            self._thread = threading.Thread(
                target=self._serve, name="workflow-v2", daemon=True
            )
            self._thread.start()
        except BaseException:
            self._lease.close()
            raise

    def close(self):
        with self._close_lock:
            if self._lease.closed:
                return
            self._stop.set()
            self._wake.set()
            self._thread.join()
            self._lease.close()

    @contextlib.contextmanager
    def _transaction(self, write=False):
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c

    def dispatch(self, method, path, q, b):
        if path != "/workflows" and not path.startswith("/workflows/"):
            return None
        if path == "/workflows":
            if method == "GET":
                project = q.get("project_id", "yingmai")
                self.store.project(project)
                with self._transaction() as c:
                    return {
                        "items": [
                            self._list_item(row)
                            for row in self._project_runs(c, project)
                        ]
                    }
            if method == "POST":
                require(
                    not self._stop.is_set(), "WORKFLOW_CLOSED", "调度服务已关闭", 503
                )
                if "project_id" in q:
                    require(
                        isinstance(b, dict) and b.get("project_id") == q["project_id"],
                        "PROJECT",
                        "请求体项目与查询项目不一致",
                    )
                return self._create(b)
            raise Fault(405, "METHOD", "工作流集合支持 GET 或 POST")
        if path == "/workflows/templates":
            require(method == "GET", "METHOD", "工作流模板只支持 GET", 405)
            return templates()
        parts = path.split("/")[2:]
        if not matches(ID, parts[0]):
            raise Fault(404, "WORKFLOW", "工作流接口不存在")
        workflow_id = parts[0]
        if len(parts) == 4 and parts[1] == "artifacts" and parts[3] == "download":
            require(method == "GET", "METHOD", "工作流成果下载只支持 GET", 405)
            with self._transaction() as c:
                self._workflow(c, workflow_id, q.get("project_id"))
                row = self._result_query(c, workflow_id, parts[2]).fetchone()
                require(row is not None, "RESULT", "工作流内没有此成果", 404)
                return self._read_result(row), "application/json; charset=utf-8"
        require(len(parts) <= 2, "WORKFLOW", "工作流接口不存在", 404)
        action = parts[1] if len(parts) == 2 else "detail"
        if action in ("cancel", "resume"):
            require(method == "POST", "METHOD", "此工作流操作只支持 POST", 405)
            require(b == {}, "ACTION_BODY", "操作请求体应为空，重试沿用不可变快照")
            require(not self._stop.is_set(), "WORKFLOW_CLOSED", "调度服务已关闭", 503)
            return self._action(workflow_id, q.get("project_id"), action)
        require(
            action in ("detail", "events", "export", "results")
            and parts != [workflow_id, "detail"],
            "WORKFLOW",
            "工作流接口不存在",
            404,
        )
        require(method == "GET", "METHOD", "此工作流接口只支持 GET", 405)
        with self._transaction() as c:
            run = self._workflow(c, workflow_id, q.get("project_id"))
            if action == "events":
                return self._events(c, workflow_id, q)
            if action == "results":
                return {
                    "items": [
                        self._result_view(row)
                        for row in self._result_query(c, workflow_id)
                    ]
                }
            if action == "export":
                return self._export(c, run)
            return self._detail(c, run)

    def project_export(self, project_id):
        """Capture the workflow index and full exports from one read snapshot."""
        self.store.project(project_id)
        with self._transaction() as c:
            runs = self._project_runs(c, project_id).fetchall()
            return {
                "items": [self._list_item(run) for run in runs],
                "exports": [self._export(c, run) for run in runs],
            }

    @staticmethod
    def _project_runs(c, project_id):
        return c.execute(
            """SELECT * FROM workflow_v2_runs WHERE project_id=?
            ORDER BY created_at DESC, workflow_id""",
            (project_id,),
        )

    @classmethod
    def _list_item(cls, row):
        summary = {
            k: row[k]
            for k in (
                "workflow_id",
                "project_id",
                "config_hash",
                "software_version",
                "state",
                "created_at",
                "updated_at",
            )
        }
        return cls._summary(summary)

    @staticmethod
    def _workflow(c, workflow_id, project=None):
        row = c.execute(
            "SELECT * FROM workflow_v2_runs WHERE workflow_id=?", (workflow_id,)
        ).fetchone()
        require(
            row is not None and (project is None or row["project_id"] == project),
            "WORKFLOW",
            "项目内没有此工作流",
            404,
        )
        return row

    @staticmethod
    def _writable(c, project):
        row = c.execute("SELECT status FROM projects WHERE id=?", (project,)).fetchone()
        require(row is not None, "PROJECT", "项目不存在", 404)
        require(row["status"] != "archived", "ARCHIVED", "归档项目为只读", 409)

    @staticmethod
    def _summary(row):
        return {**dict(row), "id": row["workflow_id"], "status": row["state"]}

    @staticmethod
    def _record(c, workflow_id, state, kind, job=None, error=None):
        c.execute(
            """INSERT INTO workflow_v2_events (workflow_id, job_id, stage_id, time, state, kind, error)
            VALUES (?,?,?,?,?,?,?)""",
            (
                workflow_id,
                job["job_id"] if job else None,
                job["stage_id"] if job else None,
                now(),
                state,
                kind,
                dumps(error) if error else None,
            ),
        )

    def _insert_attempt(self, c, workflow_id, stage_id, parent=None):
        job_id = uid("workflow-job")
        c.execute(
            """INSERT INTO workflow_v2_attempts (job_id, workflow_id, stage_id, attempt,
            parent_job_id, state, created_at) VALUES (?,?,?,?,?,'queued',?)""",
            (
                job_id,
                workflow_id,
                stage_id,
                parent["attempt"] + 1 if parent else 1,
                parent["job_id"] if parent else None,
                now(),
            ),
        )
        self._record(
            c,
            workflow_id,
            "queued",
            "attempt_queued",
            {"job_id": job_id, "stage_id": stage_id},
        )

    def _create(self, request):
        order, snapshots = validate(self.store, request)
        workflow_id, project_id = request["workflow_id"], request["project_id"]
        with self._transaction(write=True) as c:
            self._writable(c, project_id)
            require(
                not c.execute(
                    "SELECT 1 FROM workflow_v2_runs WHERE workflow_id=?", (workflow_id,)
                ).fetchone(),
                "WORKFLOW_EXISTS",
                "工作流标识已存在",
                409,
            )
            t = now()
            c.execute(
                """INSERT INTO workflow_v2_runs (workflow_id, project_id, request, config_hash,
                software_version, state, created_at, updated_at) VALUES (?,?,?,?,?,'queued',?,?)""",
                (
                    workflow_id,
                    project_id,
                    dumps(request),
                    hash_json(request),
                    VERSION,
                    t,
                    t,
                ),
            )
            self._record(c, workflow_id, "queued", "workflow_created")
            for position, stage_id in enumerate(order):
                snapshot = snapshots[stage_id]
                c.execute(
                    "INSERT INTO workflow_v2_stages VALUES (?,?,?,?,?)",
                    (
                        workflow_id,
                        stage_id,
                        position,
                        dumps(snapshot),
                        hash_json(snapshot),
                    ),
                )
                self._insert_attempt(c, workflow_id, stage_id)
            response = self._detail(c, self._workflow(c, workflow_id))
        self._wake.set()
        return response

    def _detail(self, c, run):
        workflow_id = run["workflow_id"]
        result = self._summary(unpack(run, "request"))
        result["cancel_requested"] = bool(result["cancel_requested"])
        stages = []
        for row in c.execute(CURRENT, (workflow_id,)):
            snapshot = json.loads(row["snapshot"])
            attempts = [
                self._attempt_view(c, a)
                for a in c.execute(
                    """SELECT * FROM workflow_v2_attempts
                WHERE workflow_id=? AND stage_id=? ORDER BY attempt""",
                    (workflow_id, row["stage_id"]),
                )
            ]
            stages.append(
                {
                    **snapshot["stage"],
                    **attempts[-1],
                    "snapshot": snapshot,
                    "input_hash": row["input_hash"],
                    "attempts": attempts,
                }
            )
        result["schema_version"] = SCHEMA
        result["stages"] = stages
        return result

    @staticmethod
    def _attempt_view(c, row):
        result = unpack(row, "error", "execution")
        result["status"] = row["state"]
        result["progress"] = None
        result["blockers"] = [result["error"]] if row["state"] == "blocked" else []
        result["outputs"] = [
            dict(x)
            for x in c.execute(
                """SELECT id, job_id, role, sha256,
            size_bytes, created_at FROM workflow_v2_results WHERE job_id=? ORDER BY role""",
                (row["job_id"],),
            )
        ]
        return result

    def _action(self, workflow_id, project, action):
        with self._transaction(write=True) as c:
            run = self._workflow(c, workflow_id, project)
            self._writable(c, run["project_id"])
            if action == "cancel":
                self._cancel(c, run)
            else:
                self._resume(c, run)
            response = self._detail(c, self._workflow(c, workflow_id))
        self._wake.set()
        return response

    def _cancel(self, c, run):
        require(run["state"] in ACTIVE, "WORKFLOW_TERMINAL", "工作流已结束", 409)
        if not run["cancel_requested"]:
            c.execute(
                "UPDATE workflow_v2_runs SET cancel_requested=1 WHERE workflow_id=?",
                (run["workflow_id"],),
            )
            self._record(c, run["workflow_id"], "cancelling", "cancel_requested")
            for job in c.execute(CURRENT, (run["workflow_id"],)).fetchall():
                if job["state"] == "running":
                    self._transition(c, job, "cancelling")
        self._advance(c, self._workflow(c, run["workflow_id"]), claim=False)

    def _resume(self, c, run):
        require(run["state"] not in ACTIVE, "WORKFLOW_ACTIVE", "工作流尚未结束", 409)
        workflow_id = run["workflow_id"]
        request = json.loads(run["request"])
        require(
            hash_json(request) == run["config_hash"],
            "SNAPSHOT_INTEGRITY",
            "原始请求摘要不一致",
            409,
        )
        current = list(c.execute(CURRENT, (workflow_id,)))
        _, fresh = validate(self.store, request)
        retry = set()
        for job in current:
            snapshot = self._snapshot(job)
            stage = snapshot["stage"]
            require(
                hash_json(fresh[job["stage_id"]]) == job["input_hash"],
                "SNAPSHOT_CHANGED",
                "目录记录与原始快照不同，须创建新工作流",
                409,
            )
            if job["state"] in ("failed", "cancelled", "interrupted") or (
                job["state"] == "blocked" and retry.intersection(stage["depends_on"])
            ):
                retry.add(job["stage_id"])
        require(retry, "NO_RETRY", "没有可以重试的阶段，预留引擎仍不可用", 409)
        # Successes retain their original job and output SHA. Check their bytes before reuse.
        for job in current:
            if job["state"] == "succeeded":
                for result in c.execute(
                    "SELECT * FROM workflow_v2_results WHERE job_id=?", (job["job_id"],)
                ):
                    self._read_result(result)
        c.execute(
            "UPDATE workflow_v2_runs SET state='queued', cancel_requested=0, updated_at=? WHERE workflow_id=?",
            (now(), workflow_id),
        )
        self._record(c, workflow_id, "queued", "workflow_resumed")
        for job in current:
            if job["stage_id"] in retry:
                self._insert_attempt(c, workflow_id, job["stage_id"], parent=job)

    @staticmethod
    def _snapshot(job):
        snapshot = json.loads(job["snapshot"])
        require(
            hash_json(snapshot) == job["input_hash"],
            "SNAPSHOT_INTEGRITY",
            "阶段快照摘要不一致",
            409,
        )
        return snapshot

    @staticmethod
    def _events(c, workflow_id, q):
        after, limit = q.get("after_seq", "0"), q.get("limit", "200")
        try:
            after, limit = int(after), int(limit)
        except (TypeError, ValueError, OverflowError) as exc:
            raise Fault(422, "EVENT_CURSOR", "无效的事件分页参数") from exc
        require(
            0 <= after < 2**63 and 1 <= limit <= 1000,
            "EVENT_CURSOR",
            "无效的事件分页范围",
        )
        rows = [
            unpack(x, "error")
            for x in c.execute(
                """SELECT * FROM workflow_v2_events
            WHERE workflow_id=? AND seq>? ORDER BY seq LIMIT ?""",
                (workflow_id, after, limit + 1),
            )
        ]
        items = rows[:limit]
        return {
            "items": items,
            "next_after_seq": items[-1]["seq"] if items else after,
            "has_more": len(rows) > limit,
        }

    def _export(self, c, run):
        workflow_id = run["workflow_id"]
        results = []
        for row in self._result_query(c, workflow_id):
            results.append(
                {
                    **self._result_view(row),
                    "content": json.loads(self._read_result(row)),
                }
            )
        return {
            "schema_version": "2.0-workflow-export",
            "workflow": self._detail(c, run),
            "events": [
                unpack(x, "error")
                for x in c.execute(
                    """SELECT * FROM workflow_v2_events
                    WHERE workflow_id=? ORDER BY seq""",
                    (workflow_id,),
                )
            ],
            "results": results,
        }

    @staticmethod
    def _result_query(c, workflow_id, result_id=None):
        return c.execute(
            """SELECT r.*, a.stage_id, a.workflow_id, a.attempt
            FROM workflow_v2_results r JOIN workflow_v2_attempts a ON a.job_id=r.job_id
            WHERE a.workflow_id=? AND (? IS NULL OR r.id=?) ORDER BY r.created_at,r.id""",
            (workflow_id, result_id, result_id),
        )

    @staticmethod
    def _result_view(row):
        return {
            **{k: row[k] for k in row.keys() if k != "path"},
            "filename": row["role"] + ".json",
            "download_url": f"/api/v1/workflows/{row['workflow_id']}/artifacts/{row['id']}/download",
        }

    def _read_result(self, row):
        expected = f"workflow-v2-results/{row['job_id']}.json"
        try:
            path = safe_relative(self.store.base, expected)
            require(
                row["path"] == expected and path == self.store.base / expected,
                "RESULT_INTEGRITY",
                "登记产物路径不一致",
                409,
            )
            with path.open("rb") as stream:
                raw = stream.read(REPORT_LIMIT + 1)
        except (Fault, OSError, RuntimeError) as exc:
            raise Fault(409, "RESULT_INTEGRITY", "无法安全读取登记产物") from exc
        require(
            len(raw) <= REPORT_LIMIT
            and len(raw) == row["size_bytes"]
            and sha(raw) == row["sha256"],
            "RESULT_INTEGRITY",
            "登记产物字节数或 SHA-256 不一致",
            409,
        )
        return raw

    def _transition(self, c, job, state, error=None, execution=None):
        t = now()
        if state == "running":
            c.execute(
                """UPDATE workflow_v2_attempts SET state=?, started_at=?, heartbeat_at=?,
                execution=?, execution_hash=? WHERE job_id=?""",
                (state, t, t, dumps(execution), hash_json(execution), job["job_id"]),
            )
        else:
            c.execute(
                "UPDATE workflow_v2_attempts SET state=?, error=?, finished_at=? WHERE job_id=?",
                (
                    state,
                    dumps(error) if error else None,
                    None if state in ACTIVE else t,
                    job["job_id"],
                ),
            )
        self._record(c, job["workflow_id"], state, "attempt_state", job, error)

    def _rollup(self, c, run, states):
        order = (
            "cancelling",
            "running",
            "queued",
            "failed",
            "interrupted",
            "cancelled",
            "blocked",
            "succeeded",
        )
        state = next(s for s in order if s in states.values())
        if state != run["state"]:
            c.execute(
                "UPDATE workflow_v2_runs SET state=?, updated_at=? WHERE workflow_id=?",
                (state, now(), run["workflow_id"]),
            )
            self._record(c, run["workflow_id"], state, "workflow_state")

    def _advance(self, c, run, *, claim):
        """Resolve queue transitions in topological order and optionally claim one job."""
        rows = list(c.execute(CURRENT, (run["workflow_id"],)))
        jobs = {row["stage_id"]: row for row in rows}
        states = {sid: row["state"] for sid, row in jobs.items()}
        claimed = None
        for job in rows:
            sid = job["stage_id"]
            if states[sid] != "queued":
                continue
            try:
                snapshot = self._snapshot(job)
                stage = snapshot["stage"]
                deps = stage["depends_on"]
                blocked = [
                    {
                        "stage_id": dep,
                        "job_id": jobs[dep]["job_id"],
                        "state": states[dep],
                    }
                    for dep in deps
                    if states[dep] not in (*ACTIVE, "succeeded")
                ]
                if blocked:
                    state, error = "blocked", issue(
                        "DEPENDENCY_BLOCKED", "依赖阶段未成功", dependencies=blocked
                    )
                elif any(states[dep] in ACTIVE for dep in deps):
                    continue
                elif run["cancel_requested"]:
                    state, error = "cancelled", issue("CANCELLED", "工作流已取消")
                elif not claim:
                    continue
                else:
                    resolved = self._upstream(c, stage, jobs)
                    if stage["engine_id"] != QC_ENGINE:
                        state, error = "blocked", issue(
                            "ENGINE_RESERVED",
                            RESERVED_REASON,
                            engine_id=stage["engine_id"],
                            engine_version=stage["engine_version"],
                        )
                    elif claimed is None:
                        execution = {
                            "input_hash": job["input_hash"],
                            "upstream": resolved,
                        }
                        self._transition(c, job, "running", execution=execution)
                        states[sid] = "running"
                        claimed = (run, job, snapshot, execution)
                        continue
                    else:
                        continue
            except Fault as exc:
                state, error = "failed", issue(exc.code, str(exc))
            self._transition(c, job, state, error)
            states[sid] = state
        self._rollup(c, run, states)
        return claimed

    def _upstream(self, c, stage, jobs):
        resolved = []
        results = {}
        for dep in stage["depends_on"]:
            parent = jobs[dep]
            for role in self._snapshot(parent)["stage"]["expected_roles"]:
                result = c.execute(
                    "SELECT * FROM workflow_v2_results WHERE job_id=? AND role=?",
                    (parent["job_id"], role),
                ).fetchone()
                require(
                    result is not None, "RESULT_INTEGRITY", "依赖阶段缺少登记输出", 409
                )
                self._read_result(result)
                results[dep, role] = result
        for entry in stage["inputs"]:
            if "from_stage" not in entry:
                continue
            result = results[entry["from_stage"], entry["output_role"]]
            resolved.append(
                {
                    **entry,
                    "job_id": result["job_id"],
                    "result_id": result["id"],
                    "sha256": result["sha256"],
                    "size_bytes": result["size_bytes"],
                }
            )
        return resolved

    def _recover(self):
        with self._transaction(write=True) as c:
            for run in c.execute(
                "SELECT * FROM workflow_v2_runs WHERE state IN ('queued','running','cancelling')"
            ).fetchall():
                for job in c.execute(CURRENT, (run["workflow_id"],)).fetchall():
                    if job["state"] in ("running", "cancelling"):
                        self._discard_unregistered(c, job["job_id"])
                        cancelled = (
                            job["state"] == "cancelling" or run["cancel_requested"]
                        )
                        self._transition(
                            c,
                            job,
                            "cancelled" if cancelled else "interrupted",
                            issue(
                                "CANCELLED" if cancelled else "RESTART_INTERRUPTED",
                                (
                                    "重启时保留终止请求"
                                    if cancelled
                                    else "重启发现未提交的运行阶段"
                                ),
                            ),
                        )
                self._advance(c, run, claim=False)

    def _serve(self):
        while not self._stop.is_set():
            self._wake.clear()
            try:
                claimed = self._next()
                if claimed is not None:
                    self._execute(*claimed)
                    continue
            except Exception:
                LOG.exception("Workflow scheduler pass failed")
            self._wake.wait(0.25)

    def _next(self):
        with self._transaction(write=True) as c:
            for run in c.execute(
                """SELECT * FROM workflow_v2_runs WHERE state IN ('queued','running','cancelling')
                                   ORDER BY created_at, workflow_id"""
            ).fetchall():
                if self._stop.is_set():
                    return None
                claimed = self._advance(c, run, claim=True)
                if claimed is not None:
                    return claimed
        return None

    def _execute(self, run, job, snapshot, execution):
        report = None
        error = None
        try:
            verify_catalog_snapshot(self.store, run["project_id"], snapshot)
            response = self._run_worker(job, snapshot)
            if response is None:
                error = issue("WORKER_STOPPED", "质检进程已停止")
            elif "error" in response:
                error = response["error"]
            else:
                sources = response["sources"]
                require(
                    len(sources) == len(snapshot["sources"])
                    and all(
                        all(
                            actual[k] == pinned[k]
                            for k in (
                                "sha256",
                                "asset_id",
                                "size_bytes",
                                "role",
                                "catalog_sha256",
                            )
                        )
                        for actual, pinned in zip(sources, snapshot["sources"])
                    ),
                    "WORKER_OUTPUT",
                    "质检结果与固定输入不一致",
                    500,
                )
                report = {
                    "schema_version": "2.0-asset-qc",
                    "workflow_id": run["workflow_id"],
                    "stage_id": job["stage_id"],
                    "job_id": job["job_id"],
                    "attempt": job["attempt"],
                    "project_id": run["project_id"],
                    "data_kind": snapshot["stage"]["data_kind"],
                    "operation": "inspect_data",
                    "engine_id": QC_ENGINE,
                    "engine_version": VERSION,
                    "config_hash": run["config_hash"],
                    "input_hash": job["input_hash"],
                    "execution_hash": hash_json(execution),
                    "catalog": snapshot["catalog"],
                    "upstream": execution["upstream"],
                    "sources": sources,
                    "checked_at": now(),
                }
        except Fault as exc:
            error = issue(exc.code, str(exc))
        except Exception:
            LOG.exception("Asset-QC attempt %s failed", job["job_id"])
            error = issue("WORKER_FAILED", "质检进程无法完成，请检查本机日志")
        try:
            self._finish(job, error, report)
        except (Fault, OSError, ValueError) as exc:
            LOG.exception(
                "Asset-QC attempt %s could not register its output", job["job_id"]
            )
            self._finish(
                job,
                issue(
                    "RESULT_COMMIT",
                    str(exc) if isinstance(exc, Fault) else "无法登记质检产物",
                ),
                None,
            )

    def _run_worker(self, job, snapshot):
        if self._stop.is_set():
            return None
        args = [sys.executable, "-B", "-m", "worker.workflow_qc", str(self.store.base)]
        # A file-backed stdin keeps process polling cancellable on Windows, where
        # communicate(input=...) may block while writing to a full pipe.
        with tempfile.TemporaryFile() as request_file:
            request_file.write(dumps({"snapshot": snapshot}).encode("utf-8"))
            request_file.seek(0)
            with subprocess.Popen(
                args,
                cwd=ROOT,
                stdin=request_file,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as proc:
                return self._poll_worker(job, proc)

    def _poll_worker(self, job, proc):
        deadline, beat = time.monotonic() + WORKER_TIMEOUT, time.monotonic() + 2
        try:
            while True:
                with self.store.db() as c:
                    state = c.execute(
                        "SELECT state FROM workflow_v2_attempts WHERE job_id=?",
                        (job["job_id"],),
                    ).fetchone()[0]
                    if self._stop.is_set() or state != "running":
                        return None
                    if time.monotonic() >= beat:
                        c.execute(
                            "UPDATE workflow_v2_attempts SET heartbeat_at=? WHERE job_id=? AND state='running'",
                            (now(), job["job_id"]),
                        )
                        beat = time.monotonic() + 2
                require(
                    time.monotonic() <= deadline, "WORKER_TIMEOUT", "质检进程超时", 409
                )
                try:
                    raw, stderr = proc.communicate(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    pass
            if proc.returncode:
                LOG.error(
                    "Asset-QC child %s failed: %s",
                    job["job_id"],
                    stderr[-4096:].decode("utf-8", "replace"),
                )
                raise Fault(500, "WORKER_FAILED", "质检进程异常退出")
            require(
                len(raw) <= REPORT_LIMIT, "WORKER_OUTPUT", "质检报告超过大小限制", 500
            )
            return json.loads(raw)
        finally:
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                proc.communicate()

    def _finish(self, job, error, report):
        with self._transaction(write=True) as c:
            run = self._workflow(c, job["workflow_id"])
            state = c.execute(
                "SELECT state FROM workflow_v2_attempts WHERE job_id=?",
                (job["job_id"],),
            ).fetchone()[0]
            if state == "cancelling" or run["cancel_requested"]:
                state, error = "cancelled", issue("CANCELLED", "工作流已取消")
            elif self._stop.is_set():
                state, error = "interrupted", issue(
                    "SERVICE_STOPPED", "服务关闭时中断运行阶段"
                )
            elif error:
                state = "failed"
            else:
                self._publish(c, job, report)
                state = "succeeded"
            if state != "succeeded":
                self._discard_unregistered(c, job["job_id"])
            self._transition(c, job, state, error)
            self._advance(c, run, claim=False)

    def _discard_unregistered(self, c, job_id):
        if c.execute(
            "SELECT 1 FROM workflow_v2_results WHERE job_id=?", (job_id,)
        ).fetchone():
            return
        for suffix in (".tmp", ".json"):
            relative = f"workflow-v2-results/{job_id}{suffix}"
            try:
                path = safe_relative(self.store.base, relative)
                if path == self.store.base / relative:
                    path.unlink(missing_ok=True)
            except (Fault, OSError, RuntimeError):
                LOG.warning("Unable to discard unregistered workflow file %s", relative)

    def _publish(self, c, job, report):
        raw = dumps(report).encode("utf-8")
        require(len(raw) <= REPORT_LIMIT, "RESULT_SIZE", "质检报告超过大小限制", 409)
        relative = f"workflow-v2-results/{job['job_id']}.json"
        path = safe_relative(self.store.base, relative)
        require(
            path == self.store.base / relative,
            "RESULT_INTEGRITY",
            "产物目录不能重定向",
            409,
        )
        path.parent.mkdir(exist_ok=True)
        pending = path.with_suffix(".tmp")
        with pending.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
        c.execute(
            "INSERT INTO workflow_v2_results VALUES (?,?,?,?,?,?,?)",
            (
                uid("workflow-result"),
                job["job_id"],
                "qc_report",
                relative,
                sha(raw),
                len(raw),
                now(),
            ),
        )
