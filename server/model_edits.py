"""Durable manual model edit transactions and immutable child model publication."""

from io import BytesIO
from pathlib import Path
import json
import os
import re
import tempfile

import numpy as np

from datahub import voxels
from datahub.store import current, generation
from .model_edit_geometry import (
    DEFAULT_NAMESPACE,
    NAMESPACES,
    PARAMETER_UNITS,
    Geometry,
    array_hash,
    fields,
    json_hash,
    require,
    text,
)
from .store import Fault, digest, dumps, now, sha, uid

SCHEMA = "nodsim-model-edit/2.0"
HEX_HASH = re.compile(r"[a-f0-9]{64}")


def openapi(add):
    add(
        "/models/{id}/edit-source",
        "get",
        "真实 ROI 编辑源和当前版本",
        "project_id namespace",
    )
    add("/models/{id}/edit-drafts", "post", "建立未提交模型编辑草稿", "project_id")
    add(
        "/models/{id}/mappings",
        "get",
        "父子版本真实体素归属映射",
        "project_id namespace parent_id child_id offset limit",
    )
    add(
        "/models/{id}/edit-history",
        "get",
        "版本审计事件及成果兼容性",
        "project_id namespace",
    )
    add("/edit-drafts/{id}", "get", "读取草稿及其最新预览", "project_id")
    for action, description in (
        ("preview", "验证并预览编辑"),
        ("commit", "校验哈希并发布子版本"),
        ("cancel", "取消未提交的草稿"),
    ):
        add(f"/edit-drafts/{{id}}/{action}", "post", description, "project_id")


def page(items, q, default=100, maximum=2048):
    try:
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", default))
    except (TypeError, ValueError, OverflowError):
        raise Fault(422, "EDIT_QUERY", "offset and limit must be integers") from None
    require(
        0 <= offset < 2**31 and 1 <= limit <= maximum,
        "EDIT_QUERY",
        f"Supply a nonnegative offset and a limit in [1,{maximum}]",
    )
    return {
        "total": len(items),
        "offset": offset,
        "limit": limit,
        "items": items[offset : offset + limit],
    }


def blocker(code, reason, required_input):
    return {
        "code": code,
        "reason": reason,
        "required_input": required_input,
        "status": "blocked_data",
    }


class ModelEdits:
    def __init__(self, store):
        self.store = store
        self.blobs = store.base / "model-edits" / "snapshots"
        with store.db() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS v2_edit_drafts (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id),
                    root_id TEXT NOT NULL REFERENCES objects(id),
                    base_model_id TEXT NOT NULL REFERENCES objects(id),
                    base_hash TEXT NOT NULL,
                    namespace TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('draft','cancelled','committed')),
                    preview TEXT,
                    child_model_id TEXT UNIQUE REFERENCES objects(id)
                );
                CREATE TABLE IF NOT EXISTS v2_edit_versions (
                    model_id TEXT PRIMARY KEY REFERENCES objects(id),
                    draft_id TEXT NOT NULL UNIQUE REFERENCES v2_edit_drafts(id),
                    version_hash TEXT NOT NULL,
                    mapping TEXT NOT NULL,
                    audit TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS v2_edit_heads (
                    root_id TEXT NOT NULL REFERENCES objects(id),
                    namespace TEXT NOT NULL,
                    model_id TEXT NOT NULL REFERENCES v2_edit_versions(model_id),
                    PRIMARY KEY(root_id, namespace)
                );
            """
            )

    def _project(self, c, pid, write=False):
        row = c.execute("SELECT status FROM projects WHERE id=?", (pid,)).fetchone()
        require(row is not None, "PROJECT", "Project does not exist", 404)
        if write:
            require(
                row["status"] != "archived",
                "ARCHIVED",
                "Archived projects are read-only",
                409,
            )

    def _model(self, c, model_id, pid):
        row = c.execute(
            "SELECT * FROM objects WHERE id=? AND project_id=? AND category='models'",
            (model_id, pid),
        ).fetchone()
        require(
            row is not None, "REFERENCE", "Model was not found in this project", 404
        )
        return self.store._render(row)

    def _version(self, c, mid):
        return c.execute(
            "SELECT * FROM v2_edit_versions WHERE model_id=?", (mid,)
        ).fetchone()

    @staticmethod
    def _snapshot_path(directory, expected):
        require(
            isinstance(expected, str) and HEX_HASH.fullmatch(expected),
            "EDIT_SNAPSHOT",
            "Invalid snapshot reference",
            409,
        )
        return directory / (expected + ".npz")

    def _snapshot_bytes(self, expected):
        path = self._snapshot_path(self.blobs, expected)
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise Fault(
                409, "EDIT_SNAPSHOT", "The committed ROI snapshot is unavailable"
            ) from e
        require(
            sha(raw) == expected,
            "EDIT_SNAPSHOT",
            "The committed ROI snapshot does not match its digest",
            409,
        )
        return raw

    def _save_snapshot(self, state):
        self.blobs.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.blobs, suffix=".part", delete=False
        ) as tmp:
            temp_path = Path(tmp.name)
        try:
            with temp_path.open("wb") as stream:
                rec = np.frombuffer(dumps(state.records()).encode("utf-8"), dtype="u1")
                np.savez_compressed(stream, owner=state.owner, records=rec)
                stream.flush()
                os.fsync(stream.fileno())
            checksum = digest(temp_path)
            target = self._snapshot_path(self.blobs, checksum)
            if target.is_file() and digest(target) == checksum:
                return checksum
            os.replace(temp_path, target)
            return checksum
        finally:
            temp_path.unlink(missing_ok=True)

    @staticmethod
    def _verify_owner_sources(db, meta, source):
        for field in ("labels", "classes"):
            ref = voxels.label_source(meta, field)
            path = db.path / meta["id"] / (field + ".npy")
            require(
                digest(path) == source[ref],
                "EDIT_SOURCE",
                "Cached ROI owner or class grid differs from its registered digest",
                409,
            )

    def _load(self, c, model, namespace=None):
        version = self._version(c, model["id"])
        if version:
            manifest = model["manifest"]
            bound = manifest["namespace"]
            require(
                namespace is None or namespace == bound,
                "EDIT_NAMESPACE",
                "This version belongs to a different ROI namespace",
                409,
            )
            source = manifest["source_manifest"]
            try:
                db = generation(source["generation"])
                m = db.model(bound)
                self._verify_owner_sources(db, m, source["registered_sha256"])
                with np.load(
                    BytesIO(self._snapshot_bytes(manifest["snapshot_sha256"])),
                    allow_pickle=False,
                ) as data:
                    state = Geometry(
                        db, m, data["owner"], json.loads(data["records"].tobytes())
                    )
                require(
                    json_hash(
                        {k: v for k, v in manifest.items() if k != "version_hash"}
                    )
                    == version["version_hash"]
                    and manifest["version_hash"] == version["version_hash"],
                    "EDIT_SNAPSHOT",
                    "Child manifest has an invalid digest",
                    409,
                )
                return state, manifest["root_model_id"], version["version_hash"], source
            except (OSError, ValueError, KeyError) as e:
                raise Fault(
                    409,
                    "EDIT_SNAPSHOT",
                    "The stored ROI or its original datahub generation is unavailable",
                ) from e
        namespace = namespace if namespace is not None else DEFAULT_NAMESPACE
        require(
            model["id"] == model["project_id"] + "-static"
            and model.get("dataset") == "yingmai"
            and model.get("data_kind") == "real_index",
            "EDIT_SOURCE",
            "This model has no registered real ROI owner source",
            409,
        )
        require(
            isinstance(namespace, str) and namespace in NAMESPACES,
            "EDIT_NAMESPACE",
            "Select a registered real ROI with a verified owner grid",
            409,
        )
        try:
            db = current()
            m = db.model(namespace)
            label_id, class_id = (
                voxels.label_source(m, key) for key in ("labels", "classes")
            )
            registered = {
                k: db.record(k)["sha256"]
                for k in (label_id, class_id, m["edges_source"])
            }
            self._verify_owner_sources(db, m, registered)
            state = Geometry.baseline(db, namespace)
            source = {
                "generation": db.path.name,
                "fingerprint": db.meta["fingerprint"],
                "namespace": namespace,
                "native_index": {k: m[k] for k in ("origin", "shape", "bounds")},
                "owner_ref": label_id,
                "class_ref": class_id,
                "edge_ref": m["edges_source"],
                "registered_sha256": registered,
                "original_owner_sha256": array_hash(state.owner),
                "original_classes_sha256": array_hash(voxels.grid(db, m, "classes")),
            }
            source_hash = json_hash(
                {"model_id": model["id"], "source": source, **state.fingerprints()}
            )
            return state, model["id"], source_hash, source
        except (OSError, ValueError, KeyError) as e:
            raise Fault(
                409,
                "EDIT_SOURCE",
                "Registered ROI owner, class or graph data are unavailable",
            ) from e

    @staticmethod
    def _head(c, root, namespace, initial_hash):
        row = c.execute(
            """
            SELECT h.model_id, v.version_hash FROM v2_edit_heads h
            JOIN v2_edit_versions v ON v.model_id=h.model_id
            WHERE h.root_id=? AND h.namespace=?
        """,
            (root, namespace),
        ).fetchone()
        return (row["model_id"], row["version_hash"]) if row else (root, initial_hash)

    def _current_base(self, c, row):
        model = self._model(c, row["base_model_id"], row["project_id"])
        state, root, base_hash, source = self._load(c, model, row["namespace"])
        require(
            base_hash == row["base_hash"]
            and self._head(c, root, row["namespace"], base_hash)
            == (model["id"], base_hash),
            "EDIT_CONFLICT",
            "The source or current version changed. Open a new draft from the current head.",
            409,
        )
        return model, state, source

    def _edit_source(self, c, model, q):
        namespace = q.get("namespace")
        try:
            state, root, base_hash, source = self._load(c, model, namespace)
        except Fault as e:
            if e.code not in ("EDIT_SOURCE", "EDIT_NAMESPACE"):
                raise
            return {
                "model_id": model["id"],
                "namespace": namespace,
                "editable": False,
                "namespaces": (
                    list(NAMESPACES)
                    if model["id"] == model["project_id"] + "-static"
                    else []
                ),
                "blockers": [
                    blocker(
                        e.code,
                        str(e),
                        "Verified model-scoped native ROI owner and class grids",
                    )
                ],
            }
        bound = state.meta["id"]
        head, head_hash = self._head(c, root, bound, base_hash)
        project = c.execute(
            "SELECT status FROM projects WHERE id=?", (model["project_id"],)
        ).fetchone()
        blockers = []
        if head != model["id"]:
            blockers.append(
                blocker("EDIT_STALE", "A newer version is the namespace head", head)
            )
        if project["status"] == "archived":
            blockers.append(
                blocker("ARCHIVED", "Project is read-only", "An active project")
            )
        counts = state.stats()
        return {
            "model_id": model["id"],
            "namespace": bound,
            "namespaces": list(NAMESPACES) if root == model["id"] else [bound],
            "root_model_id": root,
            "base_hash": base_hash,
            "head_model_id": head,
            "head_hash": head_hash,
            "editable": not blockers,
            "blockers": blockers,
            "counts": counts,
            "classes": sorted(counts["class_voxels"]),
            "parameter_units": PARAMETER_UNITS,
            "parameter_blockers": {
                "WI": blocker(
                    "EDIT_COMPLETION",
                    "No registered completion in this ROI",
                    "Reviewed well completion and well geometry",
                )
            },
            "domain": "native_index",
            "coordinate_order": ["IL", "XL", "k"],
            **source["native_index"],
            "source_manifest": source,
        }

    def _preview(self, row, state, operations):
        require(
            isinstance(operations, list) and 1 <= len(operations) <= 40,
            "EDIT_INPUT",
            "Supply 1–40 ordered operations",
        )
        original = state.owner.copy()
        before = state.stats()
        before_hash = state.fingerprints()
        events = state.apply(operations)
        after_hash = state.fingerprints()
        require(
            before_hash != after_hash, "EDIT_NO_CHANGE", "The draft has no net changes"
        )
        mapping = state.mapping(original)
        incompatible = [
            "simulation",
            "history_match",
            "optimization",
            "dynamic",
            "solver_state",
            "solver_flux",
        ]
        topology_or_activity = any(op["op"] != "set_parameter" for op in operations)
        incompatible += (
            ["reduction", "calibration"] if topology_or_activity else ["reduction"]
        )
        invalidation = {
            "incompatible": incompatible,
            "parent_results_reusable": False,
            "solvers_bound": False,
            "reason": "Edited index versions require their own verified parameters, adapters, and runs.",
        }
        outcome = {
            "base_hash": row["base_hash"],
            "operations": operations,
            "events": events,
            "mappings": [x for x in mapping if x["parent_id"] != x["child_id"]],
            "before": before,
            "after": state.stats(),
            "invalidation": invalidation,
            **after_hash,
        }
        # The revision changes even for an identical re-preview and binds the acknowledgement to this draft.
        outcome["revision"] = uid("preview")
        outcome["expected_hash"] = self._preview_hash(row, outcome)
        return outcome, mapping

    @staticmethod
    def _preview_hash(row, preview):
        return json_hash(
            {
                "draft_id": row["id"],
                "preview": {k: v for k, v in preview.items() if k != "expected_hash"},
            }
        )

    def _create(self, c, model, b):
        fields(b, ("namespace", "base_hash", "actor"))
        state, root, base_hash, _ = self._load(c, model, b.get("namespace"))
        namespace = state.meta["id"]
        require(
            b.get("base_hash", base_hash) == base_hash
            and self._head(c, root, namespace, base_hash) == (model["id"], base_hash),
            "EDIT_CONFLICT",
            "Select the current version and confirm its source hash",
            409,
        )
        actor = text(b.get("actor", "local-operator"), "actor", 180)
        draft = uid("edit-draft")
        c.execute(
            "INSERT INTO v2_edit_drafts(id,project_id,root_id,base_model_id,base_hash,namespace,actor,created_at,status) VALUES(?,?,?,?,?,?,?,?, 'draft')",
            (
                draft,
                model["project_id"],
                root,
                model["id"],
                base_hash,
                namespace,
                actor,
                now(),
            ),
        )
        return self._render_draft(self._draft(c, draft, model["project_id"]))

    @staticmethod
    def _draft(c, draft, pid):
        row = c.execute(
            "SELECT * FROM v2_edit_drafts WHERE id=? AND project_id=?", (draft, pid)
        ).fetchone()
        require(
            row is not None, "REFERENCE", "Draft was not found in this project", 404
        )
        return row

    @staticmethod
    def _render_draft(row):
        return {
            **dict(row),
            "preview": json.loads(row["preview"]) if row["preview"] else None,
        }

    def _commit(self, c, row, b):
        fields(b, ("expected_hash",))
        stored = json.loads(row["preview"]) if row["preview"] else None
        require(
            stored is not None
            and b.get("expected_hash") == stored["expected_hash"]
            and self._preview_hash(row, stored) == stored["expected_hash"],
            "EDIT_CONFLICT",
            "Commit requires the current preview hash",
            409,
        )
        model, state, source = self._current_base(c, row)
        actual, mapping = self._preview(row, state, stored["operations"])
        actual["revision"] = stored["revision"]
        require(
            self._preview_hash(row, actual) == stored["expected_hash"],
            "EDIT_CONFLICT",
            "The revalidated preview differs from the accepted preview",
            409,
        )
        mid = uid("model-edit")
        created = now()
        audit = {
            "draft_id": row["id"],
            "parent_model_id": model["id"],
            "child_model_id": mid,
            "namespace": row["namespace"],
            "actor": row["actor"],
            "created_at": created,
            "base_hash": row["base_hash"],
            "expected_hash": stored["expected_hash"],
            "operations": actual["operations"],
            "events": actual["events"],
            "before": actual["before"],
            "after": actual["after"],
            "invalidation": actual["invalidation"],
        }
        manifest = {
            "schema_version": SCHEMA,
            "model_id": mid,
            "parent_ids": [model["id"]],
            "project_id": model["project_id"],
            "created_at": created,
            "stage": "index_only",
            "root_model_id": row["root_id"],
            "namespace": row["namespace"],
            "source_manifest": source,
            "geometry_hash": actual["geometry_hash"],
            "physics_hash": actual["physics_hash"],
            "snapshot_sha256": self._save_snapshot(state),
            "mapping_sha256": json_hash(mapping),
            "audit_sha256": json_hash(audit),
            "counts": actual["after"],
            "owner_ref": {
                "member": "owner",
                "dtype": "<i4",
                "shape": state.meta["shape"],
                "axis_order": ["IL", "XL", "k"],
                "unassigned_label": 0,
            },
            "invalidation": actual["invalidation"],
            "parent_hash": row["base_hash"],
        }
        version_hash = json_hash(manifest)
        manifest["version_hash"] = version_hash
        body = {
            k: model.get(k)
            for k in ("dataset", "scope_id", "coordinate_domain", "data_kind")
        }
        body.update(
            parent_id=model["id"],
            version=model["version"] + 1,
            stage="index_only",
            edit_namespace=row["namespace"],
            geometry_hash=manifest["geometry_hash"],
            physics_hash=manifest["physics_hash"],
            manifest=manifest,
        )
        self.store._obj(
            c,
            model["project_id"],
            "models",
            f"{row['namespace']} · v{body['version']} · 手动编辑",
            body,
            mid,
        )
        c.execute(
            "INSERT INTO v2_edit_versions VALUES(?,?,?,?,?)",
            (mid, row["id"], version_hash, dumps(mapping), dumps(audit)),
        )
        c.execute(
            "INSERT INTO v2_edit_heads VALUES(?,?,?) ON CONFLICT(root_id,namespace) DO UPDATE SET model_id=excluded.model_id",
            (row["root_id"], row["namespace"], mid),
        )
        c.execute(
            "UPDATE v2_edit_drafts SET status='committed',child_model_id=? WHERE id=?",
            (mid, row["id"]),
        )
        return {
            "id": row["id"],
            "status": "committed",
            "child_model_id": mid,
            "model": self._model(c, mid, model["project_id"]),
        }

    @staticmethod
    def _verified_record(payload, digest_value):
        require(
            sha(payload.encode("utf-8")) == digest_value,
            "EDIT_SNAPSHOT",
            "The committed audit or mapping digest is invalid",
            409,
        )
        return json.loads(payload)

    def _mappings(self, c, model, q):
        version = self._version(c, model["id"])
        state, _, base_hash, _ = self._load(c, model, q.get("namespace"))
        if version:
            items = self._verified_record(
                version["mapping"], model["manifest"]["mapping_sha256"]
            )
        else:
            items = state.mapping(state.owner)
        for field in ("parent_id", "child_id"):
            if field in q:
                try:
                    nid = int(q[field])
                except ValueError:
                    raise Fault(
                        422, "EDIT_QUERY", f"{field} must be a positive node ID"
                    ) from None
                require(nid > 0, "EDIT_QUERY", f"{field} must be a positive node ID")
                items = [i for i in items if i[field] == nid]
        return {
            "model_id": model["id"],
            "parent_model_id": model["parent_id"],
            "namespace": state.meta["id"],
            "version_hash": base_hash,
            "coordinate_order": ["IL", "XL", "k"],
            "domain": "native_index",
            **page(items, q),
        }

    def _history(self, c, model, q):
        mid = model["id"]
        version = self._version(c, mid)
        if version:
            namespace = model["manifest"]["namespace"]
            require(
                q.get("namespace", namespace) == namespace,
                "EDIT_NAMESPACE",
                "This version belongs to a different ROI namespace",
                409,
            )
        else:
            namespace = q.get("namespace", DEFAULT_NAMESPACE)
        history = []
        while version:
            selected = self._model(c, version["model_id"], model["project_id"])
            audit = self._verified_record(
                version["audit"], selected["manifest"]["audit_sha256"]
            )
            history.append(audit)
            version = self._version(c, audit["parent_model_id"])
        return {"model_id": mid, "namespace": namespace, **page(history[::-1], q)}

    def _check_result_version(self, parts, q):
        """Keep old results queryable under their own version."""
        mid = q.get("model_version_id")
        if not mid or len(parts) != 3:
            return
        category, key, action = parts
        if category == "jobs" and action in {"view", "manifest", "artifacts"}:
            sql = "SELECT model_id FROM jobs WHERE id=? AND project_id=?"
        elif category == "artifacts" and action == "download":
            sql = "SELECT model_id FROM artifacts WHERE id=? AND project_id=?"
        else:
            return
        pid = q.get("project_id", "yingmai")
        with self.store.db() as c:
            if not self._version(c, mid):
                return
            self._model(c, mid, pid)
            row = c.execute(sql, (key, pid)).fetchone()
            require(
                row is not None,
                "REFERENCE",
                "Result was not found in this project",
                404,
            )
            require(
                row["model_id"] == mid,
                "EDIT_RESULT_INVALIDATED",
                "The result belongs to a different model version",
                409,
            )

    def dispatch(self, method, path, q, b):
        parts = path.strip("/").split("/")
        model_route = (
            len(parts) == 3
            and parts[0] == "models"
            and parts[2] in {"edit-source", "mappings", "edit-history", "edit-drafts"}
        )
        draft_route = parts[0] == "edit-drafts" and (
            len(parts) == 2
            or (len(parts) == 3 and parts[2] in {"preview", "commit", "cancel"})
        )
        if not (model_route or draft_route):
            if method == "GET":
                self._check_result_version(parts, q)
            return None
        action = parts[2] if len(parts) == 3 else None
        expected_method = (
            "GET"
            if action in (None, "edit-source", "mappings", "edit-history")
            else "POST"
        )
        require(
            method == expected_method,
            "METHOD",
            f"Use {expected_method} for this endpoint",
            405,
        )
        pid = q.get("project_id", "yingmai")
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE" if method == "POST" else "BEGIN")
            self._project(c, pid, write=method == "POST")
            if model_route:
                model = self._model(c, parts[1], pid)
                if action == "edit-drafts":
                    return self._create(c, model, b)
                return {
                    "edit-source": self._edit_source,
                    "mappings": self._mappings,
                    "edit-history": self._history,
                }[action](c, model, q)
            row = self._draft(c, parts[1], pid)
            if action is None:
                return self._render_draft(row)
            require(
                row["status"] == "draft",
                "EDIT_TERMINAL",
                "Draft has already been committed or cancelled",
                409,
            )
            if action == "cancel":
                fields(b, ())
                c.execute(
                    "UPDATE v2_edit_drafts SET status='cancelled' WHERE id=?",
                    (row["id"],),
                )
                return {"id": row["id"], "status": "cancelled"}
            if action == "preview":
                fields(b, ("operations",))
                _, state, _ = self._current_base(c, row)
                preview, _ = self._preview(row, state, b.get("operations"))
                c.execute(
                    "UPDATE v2_edit_drafts SET preview=? WHERE id=?",
                    (dumps(preview), row["id"]),
                )
                return preview
            return self._commit(c, row, b)

    def scene_dispatch(self, path, q):
        if not path.startswith("/data/"):
            return None
        mid = q.get("model_version_id")
        if not mid:
            return None
        with self.store.db() as c:
            c.execute("BEGIN")
            row = self._version(c, mid)
            if row is None:
                return None
            pid = q.get("project_id", "yingmai")
            model = self._model(c, mid, pid)
            ns = q.get("model")
            state, _, _, _ = self._load(c, model, None if ns == mid else ns)
        from .model_edit_view import VersionView

        return VersionView(model, state).dispatch(path, q)

    def export_members(self, project_id):
        """Return canonical ZIP member bytes for the committed versions in one project."""
        if isinstance(project_id, dict):
            project_id = project_id["id"]
        with self.store.db() as c:
            c.execute("BEGIN")
            self._project(c, project_id)
            rows = c.execute(
                """
                SELECT v.* FROM v2_edit_versions v JOIN objects o ON o.id=v.model_id
                WHERE o.project_id=? ORDER BY o.created_at, o.id
            """,
                (project_id,),
            ).fetchall()
            members = {}
            for version in rows:
                mid = version["model_id"]
                manifest = self._model(c, mid, project_id)["manifest"]
                prefix = f"model-edits/{mid}/"
                self._verified_record(version["audit"], manifest["audit_sha256"])
                self._verified_record(version["mapping"], manifest["mapping_sha256"])
                members[prefix + "manifest.json"] = dumps(manifest).encode("utf-8")
                members[prefix + "audit.json"] = version["audit"].encode("utf-8")
                members[prefix + "mappings.json"] = version["mapping"].encode("utf-8")
                members[prefix + "snapshot.npz"] = self._snapshot_bytes(
                    manifest["snapshot_sha256"]
                )
            return members
