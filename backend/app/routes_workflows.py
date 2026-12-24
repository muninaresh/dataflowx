"""M41 Workflows: save (revisions), validate, run, cancel and monitor. Permissions are the ones mappings use."""
import json
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from engine.workflow import Runtime, WorkflowError, validate
from engine.workflow.catalog import catalogue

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


def _validation(conn, ctx, w, spec):
    sessions = {str(r["id"]) for r in conn.execute("SELECT id FROM mapping_tasks WHERE project_id = %s AND organization_id = %s",
                                                  (w["project_id"], ctx.org_id)).fetchall()}
    conns = {r["name"] for r in conn.execute("SELECT name FROM connections WHERE workspace_id = %s AND organization_id = %s",
                                            (w["workspace_id"], ctx.org_id)).fetchall()}
    try:
        return validate(spec, sessions=sessions, connections=conns)
    except Exception as exc:      # a malformed saved document must give a message, not a server error
        return {"errors": [{"node": None, "code": "STRUCTURE", "message": f"The workflow definition is malformed ({type(exc).__name__})."}], "warnings": []}


@router.get("/workflow-components")
def workflow_components(_=Depends(current_session)):
    return catalogue()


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
            "(SELECT e.status FROM workflow_runs e WHERE e.workflow_id = w.id AND e.organization_id = w.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_status, "
            "(SELECT e.started_at FROM workflow_runs e WHERE e.workflow_id = w.id AND e.organization_id = w.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_run_at "
            "FROM workflows w WHERE w.project_id = %s AND w.organization_id = %s AND w.deleted_at IS NULL ORDER BY w.name",
            (project_id, ctx.org_id)).fetchall()


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        rev = _revision(conn, ctx, workflow_id)
    return {**w, "revision": rev["revision"], "spec": rev["spec"]}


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


@router.delete("/workflows/{workflow_id}", status_code=204)
def delete_workflow(workflow_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Soft delete: revisions and run history are kept. Refused while a run is open."""
    require(ctx, "asset.delete")
    with tenant_tx(ctx) as conn:
        w = _workflow(conn, ctx, workflow_id)
        conn.execute("SELECT 1 FROM workflows WHERE id = %s AND organization_id = %s FOR UPDATE", (workflow_id, ctx.org_id))
        if conn.execute("SELECT 1 FROM workflow_runs WHERE workflow_id = %s AND organization_id = %s AND status = ANY(%s)",
                        (workflow_id, ctx.org_id, list(OPEN))).fetchone():
            raise HTTPException(409, {"message": "this workflow cannot be deleted yet", "errors": ["a run is in progress: wait for it or cancel it"]})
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
        rev = _revision(conn, ctx, workflow_id, body.revision)
        check = _validation(conn, ctx, w, rev["spec"])
        if check["errors"]:
            raise HTTPException(422, {"message": "the workflow is not valid", "errors": [e["message"] for e in check["errors"]], "issues": check["errors"]})
        try:
            Runtime(rev["spec"], body.params).start()        # parameter names and types
        except (ValueError, WorkflowError) as exc:
            raise HTTPException(422, str(exc))
        run = conn.execute("INSERT INTO workflow_runs (organization_id, workflow_id, revision_id, status, params, started_by) "
                           "VALUES (%s,%s,%s,'queued',%s,%s) RETURNING id, status, started_at",
                           (ctx.org_id, workflow_id, rev["id"], Jsonb(body.params), ctx.user_id)).fetchone()
        audit(conn, ctx.org_id, ctx.user_id, "workflow.start", "workflow_run", run["id"], {"workflow_id": str(workflow_id), "revision": rev["revision"]})
    workflow_service.submit(run["id"], ctx.org_id)
    return {"run_id": run["id"], "status": run["status"], "revision": rev["revision"]}


_RUN_COLS = ("e.id, e.workflow_id, w.name AS workflow_name, w.project_id, r.revision, e.status, e.cancel_requested, "
             "e.started_by, e.started_at, e.finished_at, e.wake_at")
_RUN_FROM = (" FROM workflow_runs e JOIN workflows w ON w.id = e.workflow_id AND w.organization_id = e.organization_id "
             "JOIN workflow_revisions r ON r.id = e.revision_id AND r.organization_id = e.organization_id WHERE e.organization_id = %s")


@router.get("/workflow-runs")
def list_runs(workflow_id: uuid.UUID | None = Query(default=None), project_id: uuid.UUID | None = Query(default=None),
              limit: int = Query(default=50, ge=1, le=200), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.view")
    sql, args = "SELECT " + _RUN_COLS + _RUN_FROM, [ctx.org_id]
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
    return {**row, "events": events}


@router.post("/workflow-runs/{run_id}/cancel", status_code=202)
def cancel_run(run_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Asks the worker to stop the run. A mapping already running finishes; nothing new is started."""
    require(ctx, "run.execute")
    with tenant_tx(ctx) as conn:
        row = conn.execute("UPDATE workflow_runs SET cancel_requested = true WHERE id = %s AND organization_id = %s AND status = ANY(%s) RETURNING id",
                           (run_id, ctx.org_id, list(OPEN))).fetchone()
        if not row:
            if conn.execute("SELECT 1 FROM workflow_runs WHERE id = %s AND organization_id = %s", (run_id, ctx.org_id)).fetchone():
                raise HTTPException(409, "this run has already finished")
            raise HTTPException(404, "run not found")
        audit(conn, ctx.org_id, ctx.user_id, "workflow.cancel", "workflow_run", run_id, {})
    workflow_service.submit(run_id, ctx.org_id)
    return {"run_id": run_id, "cancel_requested": True}
