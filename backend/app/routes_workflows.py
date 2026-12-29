"""Workflows: save (revisions), validate, publish (M42), run, restart, cancel / terminate and monitor. Permissions are the ones mappings use."""
import json
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from engine.workflow import Runtime, WorkflowError, validate
from engine.tasks import policy as task_policy
from engine.workflow.catalog import SCRIPT_TASKS, catalogue

from . import workflow_service
from .deps import Ctx, audit, current_ctx, current_session, require, tenant_tx
from .routes_assets import _project_or_404
from .util import MAX_SPEC_BYTES

router = APIRouter(prefix="/api/v1")
EMPTY_SPEC = {"workflow_version": "1.0", "parameters": [], "variables": [], "nodes": [], "edges": [], "layout": {}}
OPEN = ("queued", "running", "waiting")


class WorkflowIn(BaseModel):
    folder_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    spec: dict | None = None


class WorkflowSpecIn(BaseModel):
    spec: dict
    note: str | None = Field(default=None, max_length=200)
    base_revision: int | None = Field(default=None, ge=1)


class WorkflowValidateIn(BaseModel):
    spec: dict


class WorkflowRunIn(BaseModel):
    params: dict = Field(default_factory=dict)
    revision: int | None = Field(default=None, ge=1)
    version: int | str | None = None          # a published version number or "latest"; neither = the latest saved revision


class WorkflowPublishIn(BaseModel):
    revision: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=200)


class WorkflowRestartIn(BaseModel):
    mode: str = Field(pattern="^(start|failed|recover)$")
    reason: str | None = Field(default=None, max_length=300)
    confirm: bool = False


def _published(conn, ctx, workflow_id, version="latest"):
    if version != "latest" and not (isinstance(version, int) and 0 < version < 2**31):
        raise HTTPException(422, "version must be a published version number or 'latest'")
    n = None if version == "latest" else version
    row = conn.execute("SELECT v.version, v.note, v.published_at, v.published_by, v.revision_id AS id, r.revision, r.spec FROM workflow_versions v "
                       "JOIN workflow_revisions r ON r.id = v.revision_id WHERE v.workflow_id = %s AND v.organization_id = %s "
                       "AND (%s::int IS NULL OR v.version = %s) ORDER BY v.version DESC LIMIT 1", (workflow_id, ctx.org_id, n, n)).fetchone()
    if not row:
        raise HTTPException(404, "published version not found")
    return row


def _cycle(conn, ctx, workflow_id, spec):
    """The chain of names if publishing this definition would let a workflow call itself."""
    def calls(s):
        return [(str(n.get("config", {}).get("workflow_id")), n.get("config", {}).get("version", "latest"))
                for n in s.get("nodes", []) if n.get("type") == "call_workflow"]
    todo, seen = [(c, [str(workflow_id)]) for c in calls(spec)], set()
    while todo:
        (target, version), path = todo.pop()
        if target in path:
            ids = path[path.index(target):] + [target]
            names = {str(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM workflows WHERE organization_id = %s", (ctx.org_id,))}
            return " -> ".join(names.get(i, i) for i in ids)
        if (target, version) in seen:
            continue
        seen.add((target, version))
        try:
            child = _published(conn, ctx, uuid.UUID(target), version if version == "latest" else int(version))
        except (HTTPException, ValueError):
            continue
        todo.extend((c, path + [target]) for c in calls(child["spec"]))
    return None


def _storable(value, what):
    """PostgreSQL JSON and text cannot hold the NUL character, NaN or infinity: say so (422) instead of failing."""
    todo = [value]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            todo.extend(v.keys())
            todo.extend(v.values())
        elif isinstance(v, list):
            todo.extend(v)
        elif (isinstance(v, str) and "\x00" in v) or (isinstance(v, float) and not math.isfinite(v)):
            raise HTTPException(422, f"{what} contains a character or number that cannot be stored (NUL, NaN or infinity)")


def _check_spec(spec):
    _storable(spec, "the workflow definition")
    if not isinstance(spec.get("nodes"), list) or not isinstance(spec.get("edges"), list):
        raise HTTPException(422, "spec needs 'nodes' and 'edges' lists")
    if len(json.dumps(spec, default=str)) > MAX_SPEC_BYTES:
        raise HTTPException(422, f"spec is larger than {MAX_SPEC_BYTES // 1024} KB")


def _workflow(conn, ctx, workflow_id):
    row = conn.execute(
        "SELECT w.id, w.project_id, w.folder_id, w.name, w.description, w.created_at, w.updated_at, p.workspace_id "
        "FROM workflows w JOIN projects p ON p.id = w.project_id AND p.organization_id = w.organization_id "
        "WHERE w.id = %s AND w.organization_id = %s AND w.deleted_at IS NULL", (workflow_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "workflow not found")
    return row


def _revision(conn, ctx, workflow_id, revision=None):
    sql = "SELECT id, revision, spec, note, created_at FROM workflow_revisions WHERE workflow_id = %s AND organization_id = %s"
    args = [workflow_id, ctx.org_id]
    if revision is not None:
        sql += " AND revision = %s"
        args.append(revision)
    row = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", args).fetchone()
    if not row:
        raise HTTPException(404, "revision not found")
    return row


def _missing_versions(conn, ctx, spec, published):
    """M43: a Call Workflow pinned to a version number that was never published must fail now, not in the middle of a run."""
    out = []
    for n in spec.get("nodes", []):
        cfg = n.get("config") or {}
        wid, version = str(cfg.get("workflow_id")), cfg.get("version", "latest")
        if n.get("type") != "call_workflow" or wid not in published or type(version) is not int or not 0 < version < 2**31:
            continue
        if not conn.execute("SELECT 1 FROM workflow_versions WHERE workflow_id = %s AND organization_id = %s AND version = %s",
                            (uuid.UUID(wid), ctx.org_id, version)).fetchone():
            out.append({"node": n.get("id"), "code": "BAD_REFERENCE", "message": f"'{n.get('name') or n.get('id')}': version {version} of the called workflow is not published."})
    return out


def _unpublished_sessions(conn, ctx, project_id, spec):
    """M44: a Run Session whose mapping has no published version fails when reached. A warning, not an error, so that
    workflows saved before M44 still start (the step may sit on a branch that is not taken)."""
    steps = [n for n in spec.get("nodes", []) if n.get("type") == "run_session" and (n.get("config") or {}).get("session_id")]
    if not steps:
        return []
    ready = {str(r["id"]) for r in conn.execute(
        "SELECT t.id FROM mapping_tasks t WHERE t.project_id = %s AND t.organization_id = %s AND EXISTS (SELECT 1 FROM mapping_versions v "
        "WHERE v.mapping_id = t.mapping_id AND v.organization_id = t.organization_id AND (t.version_label IS NULL OR v.label = t.version_label))",
        (project_id, ctx.org_id)).fetchall()}
    known = {str(r["id"]) for r in conn.execute("SELECT id FROM mapping_tasks WHERE project_id = %s AND organization_id = %s", (project_id, ctx.org_id)).fetchall()}
    return [{"node": n.get("id"), "code": "UNPUBLISHED_SESSION", "message": f"'{n.get('name') or n.get('id')}': the session's mapping has no published version."}
            for n in steps if str(n["config"]["session_id"]) in known - ready]


def _validation(conn, ctx, w, spec):
    sessions = {str(r["id"]) for r in conn.execute("SELECT id FROM mapping_tasks WHERE project_id = %s AND organization_id = %s",
                                                  (w["project_id"], ctx.org_id)).fetchall()}
    rows = conn.execute("SELECT name, type FROM connections WHERE workspace_id = %s AND organization_id = %s",
                        (w["workspace_id"], ctx.org_id)).fetchall()
    conns = {r["name"] for r in rows}
    published = {str(r["id"]) for r in conn.execute("SELECT w.id FROM workflows w WHERE w.project_id = %s AND w.organization_id = %s AND w.deleted_at IS NULL "
                                                   "AND EXISTS (SELECT 1 FROM workflow_versions v WHERE v.workflow_id = w.id)",
                                                   (w["project_id"], ctx.org_id)).fetchall()}
    try:
        check = validate(spec, sessions=sessions, connections=conns, workflows=published,
                         task_environments=workflow_service.task_environments(ctx.org_id),
                         file_connections={r["name"] for r in rows if r["type"] == "file"})
        check["errors"].extend(_missing_versions(conn, ctx, spec, published))
        check["warnings"].extend(_unpublished_sessions(conn, ctx, project_id=w["project_id"], spec=spec))
        chain = _cycle(conn, ctx, w["id"], spec)
        if chain:
            check["errors"].append({"node": None, "code": "CIRCULAR_CALL", "message": f"Workflows would call each other in a circle: {chain}."})
        return check
    except Exception as exc:      # a malformed saved document must give a message, not a server error
        return {"errors": [{"node": None, "code": "STRUCTURE", "message": f"The workflow definition is malformed ({type(exc).__name__})."}], "warnings": []}


@router.get("/workflow-components")
def workflow_components(_=Depends(current_session)):
    return catalogue()


def _require_task_execute(ctx, spec):
    """M47: starting a workflow that runs scripts needs its own permission (checked again before every task)."""
    if any(n.get("type") in SCRIPT_TASKS and (n.get("config") or {}).get("enabled") is not False for n in spec.get("nodes", [])):
        require(ctx, "task.execute")


@router.get("/task-environments")
def get_task_environments(ctx: Ctx = Depends(current_ctx)):
    """Names only: what a task may choose from. Server paths and secret references are never sent."""
    require(ctx, "asset.read")
    environments = workflow_service.task_environments(ctx.org_id)
    return {"enabled": bool(environments), "environments": [task_policy.public_view(e) for _, e in sorted(environments.items())]}


_TASK_COLS = ("t.id, t.run_id, w.id AS workflow_id, w.name AS workflow_name, t.node, t.frame, t.attempt, t.task_type, t.task_name, t.environment, "
              "t.status, t.exit_code, t.started_at, t.finished_at, t.duration_ms, t.error_code, t.error_message")
_TASK_FROM = (" FROM workflow_task_executions t JOIN workflow_runs e ON e.id = t.run_id AND e.organization_id = t.organization_id "
              "JOIN workflows w ON w.id = e.workflow_id AND w.organization_id = e.organization_id WHERE t.organization_id = %s")


@router.get("/task-executions")
def list_task_executions(run_id: uuid.UUID | None = Query(default=None), project_id: uuid.UUID | None = Query(default=None), status: str | None = Query(default=None, max_length=20),
                         limit: int = Query(default=100, ge=1, le=500), ctx: Ctx = Depends(current_ctx)):
    """Every attempt of every script task, newest first, without output."""
    require(ctx, "run.view")
    sql, args = "SELECT " + _TASK_COLS + _TASK_FROM, [ctx.org_id]
    for clause, value in ((" AND t.run_id = %s", run_id), (" AND w.project_id = %s", project_id), (" AND t.status = %s", status)):
        if value:
            sql += clause
            args.append(value)
    with tenant_tx(ctx) as conn:
        return conn.execute(sql + " ORDER BY t.started_at DESC, t.attempt DESC LIMIT %s", args + [limit]).fetchall()


@router.get("/task-executions/{task_id}")
def get_task_execution(task_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """One attempt in full. Output may hold sensitive data, so it needs task.output.view and each look is audited."""
    require(ctx, "run.view")
    may = "task.output.view" in ctx.permissions
    with tenant_tx(ctx) as conn:
        row = conn.execute("SELECT " + _TASK_COLS + ", t.stdout, t.stderr, t.stdout_truncated, t.stderr_truncated, t.details" + _TASK_FROM + " AND t.id = %s",
                           (ctx.org_id, task_id)).fetchone()
        if not row:
            raise HTTPException(404, "task execution not found")
        if may:
            audit(conn, ctx.org_id, ctx.user_id, "task.output.view", "workflow_task", task_id, {})
        else:
            row.update(stdout=None, stderr=None, details=None)
    return {**row, "output_hidden": not may}


@router.post("/projects/{project_id}/workflows", status_code=201)
def create_workflow(project_id: uuid.UUID, body: WorkflowIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    _storable([body.name, body.description], "the name or description")
    spec = body.spec if body.spec is not None else EMPTY_SPEC
    _check_spec(spec)
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        if body.folder_id and not conn.execute("SELECT 1 FROM folders WHERE id = %s AND project_id = %s AND organization_id = %s",
                                               (body.folder_id, project_id, ctx.org_id)).fetchone():
            raise HTTPException(422, "folder not found in this project")
        try:
            w = conn.execute("INSERT INTO workflows (organization_id, project_id, folder_id, name, description, created_by) "
                             "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id, project_id, folder_id, name, description, created_at",
                             (ctx.org_id, project_id, body.folder_id, body.name.strip(), body.description, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a workflow with this name already exists in this folder")
        conn.execute("INSERT INTO workflow_revisions (organization_id, workflow_id, revision, spec, note, created_by) VALUES (%s,%s,1,%s,%s,%s)",
                     (ctx.org_id, w["id"], Jsonb(spec), "created", ctx.user_id))
        audit(conn, ctx.org_id, ctx.user_id, "workflow.create", "workflow", w["id"], {"name": w["name"]})
    return {**w, "revision": 1}


@router.get("/projects/{project_id}/workflows")
def list_workflows(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        return conn.execute(
            "SELECT w.id, w.folder_id, w.name, w.description, w.updated_at, "
            "(SELECT max(revision) FROM workflow_revisions r WHERE r.workflow_id = w.id AND r.organization_id = w.organization_id) AS latest_revision, "
            "(SELECT max(version) FROM workflow_versions v WHERE v.workflow_id = w.id AND v.organization_id = w.organization_id) AS published_version, "
            "(SELECT e.status FROM workflow_runs e WHERE e.workflow_id = w.id AND e.organization_id = w.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_status, "
            "(SELECT e.cancel_requested FROM workflow_runs e WHERE e.workflow_id = w.id AND e.organization_id = w.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_cancel_requested, "
            "(SELECT e.started_at FROM workflow_runs e WHERE e.workflow_id = w.id AND e.organization_id = w.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_run_at "
            "FROM workflows w WHERE w.project_id = %s AND w.organization_id = %s AND w.deleted_at IS NULL ORDER BY w.name",
            (project_id, ctx.org_id)).fetchall()


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        rev = _revision(conn, ctx, workflow_id)
        latest = conn.execute("SELECT max(version) AS v FROM workflow_versions WHERE workflow_id = %s AND organization_id = %s",
                              (workflow_id, ctx.org_id)).fetchone()["v"]
    return {**w, "revision": rev["revision"], "spec": rev["spec"], "published_version": latest}


@router.put("/workflows/{workflow_id}")
def save_workflow(workflow_id: uuid.UUID, body: WorkflowSpecIn, ctx: Ctx = Depends(current_ctx)):
    """Saves a new revision. A draft with validation errors can be saved; it cannot be run."""
    require(ctx, "asset.write")
    _check_spec(body.spec)
    _storable(body.note, "the note")
    with tenant_tx(ctx) as conn:
        _workflow(conn, ctx, workflow_id)
        conn.execute("SELECT 1 FROM workflows WHERE id = %s AND organization_id = %s FOR UPDATE", (workflow_id, ctx.org_id))
        latest = _revision(conn, ctx, workflow_id)
        if body.base_revision is not None and body.base_revision != latest["revision"]:
            raise HTTPException(409, f"someone saved revision {latest['revision']} since you opened revision {body.base_revision}: reload before saving")
        number = latest["revision"] + 1
        conn.execute("INSERT INTO workflow_revisions (organization_id, workflow_id, revision, spec, note, created_by) VALUES (%s,%s,%s,%s,%s,%s)",
                     (ctx.org_id, workflow_id, number, Jsonb(body.spec), body.note, ctx.user_id))
        conn.execute("UPDATE workflows SET updated_at = now() WHERE id = %s AND organization_id = %s", (workflow_id, ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "workflow.save", "workflow", workflow_id, {"revision": number})
    return {"id": workflow_id, "revision": number}


@router.post("/workflows/{workflow_id}/validate")
def validate_workflow(workflow_id: uuid.UUID, body: WorkflowValidateIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    _check_spec(body.spec)
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        return _validation(conn, ctx, w, body.spec)


@router.post("/workflows/{workflow_id}/publish", status_code=201)
def publish_workflow(workflow_id: uuid.UUID, body: WorkflowPublishIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    _storable(body.note, "the note")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        conn.execute("SELECT 1 FROM workflows WHERE id = %s AND organization_id = %s FOR UPDATE", (workflow_id, ctx.org_id))
        rev = _revision(conn, ctx, workflow_id, body.revision)
        check = _validation(conn, ctx, w, rev["spec"])
        if check["errors"]:
            raise HTTPException(422, {"message": "the workflow cannot be published", "errors": [e["message"] for e in check["errors"]], "issues": check["errors"]})
        number = conn.execute("SELECT COALESCE(max(version), 0) + 1 AS n FROM workflow_versions WHERE workflow_id = %s AND organization_id = %s",
                              (workflow_id, ctx.org_id)).fetchone()["n"]
        conn.execute("INSERT INTO workflow_versions (organization_id, workflow_id, version, revision_id, note, published_by) VALUES (%s,%s,%s,%s,%s,%s)",
                     (ctx.org_id, workflow_id, number, rev["id"], body.note, ctx.user_id))
        audit(conn, ctx.org_id, ctx.user_id, "workflow.publish", "workflow", workflow_id, {"version": number, "revision": rev["revision"]})
    return {"id": workflow_id, "version": number, "revision": rev["revision"]}


@router.get("/workflows/{workflow_id}/versions")
def list_versions(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _workflow(conn, ctx, workflow_id)
        return conn.execute("SELECT v.version, r.revision, v.note, v.published_at, u.email AS published_by FROM workflow_versions v "
                            "JOIN workflow_revisions r ON r.id = v.revision_id JOIN users u ON u.id = v.published_by "
                            "WHERE v.workflow_id = %s AND v.organization_id = %s ORDER BY v.version DESC", (workflow_id, ctx.org_id)).fetchall()


@router.get("/workflows/{workflow_id}/versions/{version}")
def get_version(workflow_id: uuid.UUID, version: int, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _workflow(conn, ctx, workflow_id)
        v = _published(conn, ctx, workflow_id, version)
    return {k: v[k] for k in ("version", "revision", "note", "published_at", "spec")}


@router.delete("/workflows/{workflow_id}", status_code=204)
def delete_workflow(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Soft delete: revisions and run history are kept. Refused while a run is open."""
    require(ctx, "asset.delete")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        conn.execute("SELECT 1 FROM workflows WHERE id = %s AND organization_id = %s FOR UPDATE", (workflow_id, ctx.org_id))
        if conn.execute("SELECT 1 FROM workflow_runs WHERE workflow_id = %s AND organization_id = %s AND status = ANY(%s)",
                        (workflow_id, ctx.org_id, list(OPEN))).fetchone():
            raise HTTPException(409, {"message": "this workflow cannot be deleted yet", "errors": ["a run is in progress: wait for it or stop it"]})
        conn.execute("UPDATE workflows SET deleted_at = now(), deleted_by = %s, folder_id = NULL WHERE id = %s AND organization_id = %s",
                     (ctx.user_id, workflow_id, ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "workflow.delete", "workflow", workflow_id, {"name": w["name"]})


@router.post("/workflows/{workflow_id}/run", status_code=202)
def run_workflow(workflow_id: uuid.UUID, body: WorkflowRunIn, ctx: Ctx = Depends(current_ctx)):
    """Validates, records the run as queued and hands it to the background worker."""
    require(ctx, "run.execute")
    _storable(body.params, "a parameter value")
    if len(json.dumps(body.params, default=str)) > 100_000:
        raise HTTPException(422, "parameter values are too large")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        if body.version is not None and body.revision is not None:
            raise HTTPException(422, "give either a revision or a published version")
        rev = _published(conn, ctx, workflow_id, body.version) if body.version is not None else _revision(conn, ctx, workflow_id, body.revision)
        _require_task_execute(ctx, rev["spec"])
        check = _validation(conn, ctx, w, rev["spec"])
        if check["errors"]:
            raise HTTPException(422, {"message": "the workflow is not valid", "errors": [e["message"] for e in check["errors"]], "issues": check["errors"]})
        try:
            Runtime(rev["spec"], body.params).start()        # parameter names and types
        except (ValueError, WorkflowError) as exc:
            raise HTTPException(422, str(exc))
        run = conn.execute("INSERT INTO workflow_runs (organization_id, workflow_id, revision_id, version_no, status, params, started_by) "
                           "VALUES (%s,%s,%s,%s,'queued',%s,%s) RETURNING id, status, started_at",
                           (ctx.org_id, workflow_id, rev["id"], rev.get("version"), Jsonb(body.params), ctx.user_id)).fetchone()
        audit(conn, ctx.org_id, ctx.user_id, "workflow.start", "workflow_run", run["id"], {"workflow_id": str(workflow_id), "revision": rev["revision"]})
    workflow_service.submit(run["id"], ctx.org_id)
    return {"run_id": run["id"], "status": run["status"], "revision": rev["revision"]}


_RUN_COLS = ("e.id, e.workflow_id, w.name AS workflow_name, w.project_id, r.revision, e.status, e.cancel_requested, "
             "e.started_by, e.started_at, e.finished_at, e.wake_at, e.version_no, e.terminate_requested, e.parent_run_id, e.parent_node, "
             "e.restart_of, e.restart_type, e.restart_reason, e.recovery_count")
_RUN_FROM = (" FROM workflow_runs e JOIN workflows w ON w.id = e.workflow_id AND w.organization_id = e.organization_id "
             "JOIN workflow_revisions r ON r.id = e.revision_id AND r.organization_id = e.organization_id WHERE e.organization_id = %s")


@router.get("/workflow-runs")
def list_runs(workflow_id: uuid.UUID | None = Query(default=None), project_id: uuid.UUID | None = Query(default=None),
              limit: int = Query(default=50, ge=1, le=200), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.view")
    sql, args = "SELECT " + _RUN_COLS + ", e.result->>'reason' AS reason, (w.deleted_at IS NOT NULL) AS workflow_deleted" + _RUN_FROM, [ctx.org_id]
    if workflow_id:
        sql += " AND e.workflow_id = %s"
        args.append(workflow_id)
    if project_id:
        sql += " AND w.project_id = %s"
        args.append(project_id)
    with tenant_tx(ctx) as conn:
        return conn.execute(sql + " ORDER BY e.started_at DESC LIMIT %s", args + [limit]).fetchall()


@router.get("/workflow-runs/{run_id}")
def get_run(run_id: uuid.UUID, after: int = Query(default=0, ge=0), ctx: Ctx = Depends(current_ctx)):
    """One run with its result and the log entries after the given sequence number (for polling)."""
    require(ctx, "run.view")
    with tenant_tx(ctx) as conn:
        row = conn.execute("SELECT " + _RUN_COLS + ", e.params, e.result" + _RUN_FROM + " AND e.id = %s", (ctx.org_id, run_id)).fetchone()
        if not row:
            raise HTTPException(404, "run not found")
        events = conn.execute("SELECT seq, at, frame, node, event, level, message, data FROM workflow_run_events "
                              "WHERE run_id = %s AND organization_id = %s AND seq > %s ORDER BY seq LIMIT 1000", (run_id, ctx.org_id, after)).fetchall()
        children = conn.execute("SELECT c.id, c.parent_node, c.status, c.cancel_requested, c.version_no, w.name AS workflow_name FROM workflow_runs c "
                                "JOIN workflows w ON w.id = c.workflow_id WHERE c.parent_run_id = %s AND c.organization_id = %s ORDER BY c.started_at",
                                (run_id, ctx.org_id)).fetchall()
    return {**row, "events": events, "children": children, **_derived(row)}


def _derived(row):
    """What can be done with a run now, decided by the server so the screen never guesses."""
    open_, result = row["status"] in OPEN, row["result"] or {}
    failed = [n for n, s in (result.get("nodes") or {}).items() if s.get("status") == "failed" and not s.get("handled")]
    interrupted = any(e.get("code") == "ACTIVITY_INTERRUPTED" and not e.get("handled") for e in result.get("errors") or [])
    child = row["parent_run_id"] is not None
    phase = ("terminating" if row["terminate_requested"] else "cancelling") if open_ and row["cancel_requested"] else None
    return {"phase": phase, "failed_steps": failed,
            "actions": {"cancel": open_ and not row["cancel_requested"], "terminate": open_ and not row["terminate_requested"],
                        "restart_start": not open_ and not child,
                        "restart_failed": row["status"] == "failed" and bool(failed) and not child and not interrupted,
                        "recover": row["status"] == "failed" and interrupted and not child}}


@router.post("/workflow-runs/{run_id}/restart", status_code=202)
def restart_run(run_id: uuid.UUID, body: WorkflowRestartIn, ctx: Ctx = Depends(current_ctx)):
    """A new run linked to the original, on the same revision. 'start' runs everything; 'failed' and 'recover' keep completed steps."""
    require(ctx, "run.execute")
    _storable(body.reason, "the reason")
    with tenant_tx(ctx) as conn:
        old = conn.execute("SELECT e.*, r.spec, w.project_id, p.workspace_id, w.id AS wid FROM workflow_runs e "
                           "JOIN workflow_revisions r ON r.id = e.revision_id JOIN workflows w ON w.id = e.workflow_id AND w.deleted_at IS NULL "
                           "JOIN projects p ON p.id = w.project_id WHERE e.id = %s AND e.organization_id = %s FOR UPDATE OF e", (run_id, ctx.org_id)).fetchone()
        if not old:
            raise HTTPException(404, "run not found")
        allowed = _derived(old)["actions"]["restart_" + body.mode if body.mode != "recover" else "recover"]
        if not allowed:
            raise HTTPException(409, "this run is not eligible for that operation")
        if body.mode != "start" and conn.execute("SELECT 1 FROM workflow_runs WHERE restart_of = %s AND organization_id = %s AND status = ANY(%s)",
                                                 (run_id, ctx.org_id, list(OPEN))).fetchone():
            raise HTTPException(409, "a restart of this run is already in progress")
        _require_task_execute(ctx, old["spec"])
        check = _validation(conn, ctx, {"id": old["wid"], "project_id": old["project_id"], "workspace_id": old["workspace_id"]}, old["spec"])
        if check["errors"]:
            raise HTTPException(422, {"message": "that version can no longer run", "errors": [e["message"] for e in check["errors"]]})
        new_id, state, events = uuid.uuid4(), None, []
        if body.mode != "start":
            rt, plan = Runtime.resume(old["spec"], old["state"], params=old["params"], execution_id=str(new_id), data_root=workflow_service.DATA_ROOT, trigger=old["trigger_event"])
            if plan["risks"] and not body.confirm:
                raise HTTPException(409, {"message": "confirm before work is repeated", "confirm_required": True, "errors": plan["risks"]})
            state, events = workflow_service.jsonb(rt.to_state()), rt.take_events()
        conn.execute("INSERT INTO workflow_runs (id, organization_id, workflow_id, revision_id, version_no, status, params, state, started_by, "
                     "restart_of, restart_type, restart_reason, trigger_event) VALUES (%s,%s,%s,%s,%s,'queued',%s,%s,%s,%s,%s,%s,%s)",
                     (new_id, ctx.org_id, old["workflow_id"], old["revision_id"], old["version_no"], Jsonb(old["params"]), state,
                      ctx.user_id, run_id, body.mode, body.reason, Jsonb(old["trigger_event"]) if old["trigger_event"] else None))
        for e in events:
            conn.execute("INSERT INTO workflow_run_events (organization_id, run_id, seq, at, event, level, message, data) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                         (ctx.org_id, new_id, e["seq"], e["at"], e["event"], e["level"], e["message"], Jsonb(e["data"])))
        audit(conn, ctx.org_id, ctx.user_id, "workflow.restart", "workflow_run", new_id, {"original": str(run_id), "mode": body.mode})
    workflow_service.submit(new_id, ctx.org_id)
    return {"run_id": new_id, "restart_type": body.mode}


@router.post("/workflow-runs/{run_id}/terminate", status_code=202)
def terminate_run(run_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Stops as strongly as is safe. A running mapping cannot be interrupted: the run ends only after it has."""
    return _stop_run(run_id, ctx, True)


@router.post("/workflow-runs/{run_id}/cancel", status_code=202)
def cancel_run(run_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Asks the worker to stop the run. A mapping already running finishes; nothing new is started."""
    return _stop_run(run_id, ctx, False)


def _stop_run(run_id, ctx, terminate):
    require(ctx, "run.execute")
    with tenant_tx(ctx) as conn:
        row = conn.execute("UPDATE workflow_runs SET cancel_requested = true, terminate_requested = terminate_requested OR %s "
                           "WHERE id = %s AND organization_id = %s AND status = ANY(%s) RETURNING id",
                           (terminate, run_id, ctx.org_id, list(OPEN))).fetchone()
        if not row:
            if conn.execute("SELECT 1 FROM workflow_runs WHERE id = %s AND organization_id = %s", (run_id, ctx.org_id)).fetchone():
                raise HTTPException(409, "this run has already finished")
            raise HTTPException(404, "run not found")
        audit(conn, ctx.org_id, ctx.user_id, "workflow.terminate" if terminate else "workflow.cancel", "workflow_run", run_id, {})
    workflow_service.submit(run_id, ctx.org_id)
    return {"run_id": run_id, "cancel_requested": True, "terminate_requested": terminate}
