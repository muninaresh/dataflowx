"""Mappings: save (revisions), validate, publish (immutable versions), run, run history.

Rules (design document 7.9, 9.1):
  * every save is a new revision; nothing is overwritten
  * only a mapping that validates can be published; a published version never changes
  * a normal run executes the latest PUBLISHED version; running the draft is explicit
  * every run records the exact revision it executed
"""
import copy
import json
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from typing import Any

from pydantic import BaseModel, Field

from engine.analysis import analyze_spec
from engine.expression import OPERATOR_DOCS, SYSTEM_VARIABLE_DOCS, describe_functions
from engine.jsonx import JsonPathError, designer_view
from engine.ops import SpecError
from engine.preview import DEFAULT_ROWS, DEFAULT_SAMPLE_ROWS, MAX_ROWS, MAX_SAMPLE_ROWS, preview_node
from engine.runner import run_spec
from engine.spec import build_plan, save_blockers
from engine.ws_test import run_test as run_web_service_test

from .deps import Ctx, audit, current_ctx, current_session, require, tenant_tx
from .routes_assets import _project_or_404
from .routes_connections import make_resolver
from .mapplet_db import pin_or_422
from .util import check_spec_structure

router = APIRouter(prefix="/api/v1")
DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")
EMPTY_SPEC = {"spec_version": "1.0", "nodes": [], "edges": [], "layout": {}}
STATUSES = {"succeeded", "succeeded_with_warnings", "failed"}


class MappingIn(BaseModel):
    folder_id: uuid.UUID | None = None  # None = top level of the project
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    spec: dict | None = None


class SpecIn(BaseModel):
    spec: dict
    note: str | None = Field(default=None, max_length=200)
    base_revision: int | None = Field(default=None, ge=1)  # the revision you started from; protects against overwriting someone else's save


class ValidateIn(BaseModel):
    revision: int | None = Field(default=None, ge=1)


class AnalyzeIn(BaseModel):
    spec: dict


class PreviewIn(BaseModel):
    spec: dict                                                  # the DRAFT mapping as the designer holds it (nothing is saved)
    node_id: str = Field(min_length=1, max_length=100)
    rows: int = Field(default=DEFAULT_ROWS, ge=1, le=MAX_ROWS)                          # rows shown on each side
    sample_rows: int = Field(default=DEFAULT_SAMPLE_ROWS, ge=1, le=MAX_SAMPLE_ROWS)     # rows read from each source
    params: dict = Field(default_factory=dict)


class FlattenInferIn(BaseModel):
    samples: list[Any] = Field(min_length=1, max_length=20)   # sample JSON documents, as text or as parsed JSON
    root: str = Field(default="", max_length=200)
    delimiter: str = Field(default="_", min_length=1, max_length=3)
    prefix: str = Field(default="", max_length=100)
    explode: list[str] = Field(default_factory=list, max_length=50)
    max_depth: int = Field(default=8, ge=1, le=20)


MAX_SAMPLE_BYTES = 2 * 1024 * 1024


class WebServiceTestIn(BaseModel):
    config: dict                                                # the Web Service node's settings as the designer holds them (unsaved)
    sample: dict = Field(default_factory=dict)                  # {incoming field: test value}: stands for one incoming row
    field_types: dict = Field(default_factory=dict)             # {incoming field: datatype}, to type the test values
    params: dict = Field(default_factory=dict)                  # mapping parameter values
    declared_params: list[str] = Field(default_factory=list, max_length=200)
    confirm_unsafe: bool = False                                # must be true to send POST / PUT / PATCH / DELETE


class PublishIn(BaseModel):
    label: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    revision: int | None = Field(default=None, ge=1)


class RunIn(BaseModel):
    version: str | None = Field(default=None, max_length=32)  # default: latest published
    draft: bool = False                                        # run the latest revision instead
    params: dict = Field(default_factory=dict)


def _mapping(conn, ctx, mapping_id):
    row = conn.execute(
        "SELECT m.id, m.project_id, m.folder_id, m.name, m.description, m.created_at, m.updated_at, p.workspace_id "
        "FROM mappings m JOIN projects p ON p.id = m.project_id AND p.organization_id = m.organization_id "
        "WHERE m.id = %s AND m.organization_id = %s AND m.deleted_at IS NULL", (mapping_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "mapping not found")
    return row


def _revision(conn, ctx, mapping_id, revision=None):
    sql = ("SELECT id, revision, spec, note, created_at FROM mapping_revisions WHERE mapping_id = %s AND organization_id = %s")
    args = [mapping_id, ctx.org_id]
    if revision is not None:
        sql += " AND revision = %s"
        args.append(revision)
    row = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", args).fetchone()
    if not row:
        raise HTTPException(404, "revision not found")
    return row


def _versions(conn, ctx, mapping_id):
    return conn.execute(
        "SELECT v.id, v.label, r.revision, v.published_at FROM mapping_versions v "
        "JOIN mapping_revisions r ON r.id = v.revision_id AND r.organization_id = v.organization_id "
        "WHERE v.mapping_id = %s AND v.organization_id = %s ORDER BY v.published_at DESC", (mapping_id, ctx.org_id)).fetchall()


def _validate(ctx, workspace_id, spec) -> dict:
    """Run the engine's validation (checks fields, expressions, connections). Holds no database transaction open.
    'port_fields' carries the columns of output ports that differ from the node's own (Data Validation's \"invalid\");
    'meta' carries extra facts for the designer's pickers (for example the columns of a Lookup source)."""
    return analyze_spec(spec, DATA_ROOT, make_resolver(ctx, workspace_id))


def _structure_or_422(spec):
    problem = check_spec_structure(spec)
    if problem:
        raise HTTPException(422, problem)


@router.post("/projects/{project_id}/mappings", status_code=201)
def create_mapping(project_id: uuid.UUID, body: MappingIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    spec = body.spec if body.spec is not None else EMPTY_SPEC
    _structure_or_422(spec)
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        spec = pin_or_422(conn, ctx, project_id, spec)
        if body.folder_id and not conn.execute("SELECT 1 FROM folders WHERE id = %s AND project_id = %s AND organization_id = %s",
                                               (body.folder_id, project_id, ctx.org_id)).fetchone():
            raise HTTPException(422, "folder not found in this project")
        try:
            m = conn.execute(
                "INSERT INTO mappings (organization_id, project_id, folder_id, name, description, created_by) VALUES (%s,%s,%s,%s,%s,%s) "
                "RETURNING id, project_id, folder_id, name, description, created_at",
                (ctx.org_id, project_id, body.folder_id, body.name.strip(), body.description, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a mapping with this name already exists in this folder")
        conn.execute("INSERT INTO mapping_revisions (organization_id, mapping_id, revision, spec, note, created_by) VALUES (%s,%s,1,%s,%s,%s)",
                     (ctx.org_id, m["id"], Jsonb(spec), "created", ctx.user_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapping.create", "mapping", m["id"], {"name": m["name"]})
    return {**m, "revision": 1}


@router.get("/projects/{project_id}/mappings")
def list_mappings(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        return conn.execute(
            "SELECT m.id, m.folder_id, m.name, m.description, m.updated_at, "
            "(SELECT max(revision) FROM mapping_revisions r WHERE r.mapping_id = m.id AND r.organization_id = m.organization_id) AS latest_revision, "
            "(SELECT v.label FROM mapping_versions v WHERE v.mapping_id = m.id AND v.organization_id = m.organization_id ORDER BY v.published_at DESC LIMIT 1) AS latest_version "
            "FROM mappings m WHERE m.project_id = %s AND m.organization_id = %s AND m.deleted_at IS NULL ORDER BY m.name", (project_id, ctx.org_id)).fetchall()


def mapping_dependencies(conn, ctx, mapping_id) -> dict:
    """What depends on a mapping, for the delete confirmation and for the delete itself.
    sessions: sessions (mapping tasks) that run it. BLOCK the delete: they would be left with nothing to run.
    running:  runs in progress. BLOCK the delete: a run is using it right now.
    history:  runs, revisions and published versions. Kept (they are immutable and the run history points at them); shown for information."""
    sessions = conn.execute("SELECT t.id, t.name, t.version_label FROM mapping_tasks t WHERE t.mapping_id = %s AND t.organization_id = %s ORDER BY t.name",
                            (mapping_id, ctx.org_id)).fetchall()
    running = conn.execute("SELECT count(*) AS n FROM executions WHERE mapping_id = %s AND organization_id = %s AND status = 'running'",
                           (mapping_id, ctx.org_id)).fetchone()["n"]
    counts = conn.execute(
        "SELECT (SELECT count(*) FROM executions WHERE mapping_id = %s AND organization_id = %s) AS runs, "
        "(SELECT count(*) FROM mapping_revisions WHERE mapping_id = %s AND organization_id = %s) AS revisions, "
        "(SELECT count(*) FROM mapping_versions WHERE mapping_id = %s AND organization_id = %s) AS versions",
        (mapping_id, ctx.org_id) * 3).fetchone()
    blockers = []
    if sessions:
        blockers.append(f"{len(sessions)} session{'s' if len(sessions) != 1 else ''} run this mapping ({', '.join(s['name'] for s in sessions[:5])}"
                        f"{', …' if len(sessions) > 5 else ''}): delete {'them' if len(sessions) != 1 else 'it'} first")
    if running:
        blockers.append(f"{running} run{'s are' if running != 1 else ' is'} in progress: wait until {'they finish' if running != 1 else 'it finishes'}")
    return {"sessions": sessions, "running": running, "runs": counts["runs"], "revisions": counts["revisions"], "versions": counts["versions"],
            "blockers": blockers, "can_delete": not blockers}


@router.get("/mappings/{mapping_id}/dependencies")
def get_mapping_dependencies(mapping_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """What would stop, or be kept, if this mapping were deleted. The confirmation window shows it before anything is deleted."""
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        return {"id": m["id"], "name": m["name"], **mapping_dependencies(conn, ctx, mapping_id)}


@router.delete("/mappings/{mapping_id}", status_code=204)
def delete_mapping(mapping_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Deletes a mapping (softly: see db/migrations/010). Refused while a session uses it or a run is in progress.
    Run history, revisions and published versions are kept, so past runs stay explainable."""
    require(ctx, "asset.delete")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        # lock the row so a run or a new session cannot slip in between the check and the delete
        conn.execute("SELECT 1 FROM mappings WHERE id = %s AND organization_id = %s FOR UPDATE", (mapping_id, ctx.org_id))
        dep = mapping_dependencies(conn, ctx, mapping_id)
        if dep["blockers"]:
            raise HTTPException(409, {"message": "this mapping cannot be deleted yet", "errors": dep["blockers"]})
        conn.execute("UPDATE mappings SET deleted_at = now(), deleted_by = %s, folder_id = NULL, updated_at = now() WHERE id = %s AND organization_id = %s",
                     (ctx.user_id, mapping_id, ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapping.delete", "mapping", mapping_id,
              {"name": m["name"], "folder_id": str(m["folder_id"]) if m["folder_id"] else None, "kept_runs": dep["runs"], "kept_versions": dep["versions"]})


@router.get("/mappings/{mapping_id}")
def get_mapping(mapping_id: uuid.UUID, revision: int | None = Query(default=None, ge=1), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        rev = _revision(conn, ctx, mapping_id, revision)
        return {"id": m["id"], "project_id": m["project_id"], "folder_id": m["folder_id"], "workspace_id": m["workspace_id"], "name": m["name"],
                "description": m["description"], "revision": rev["revision"], "spec": rev["spec"], "note": rev["note"],
                "revision_created_at": rev["created_at"], "versions": _versions(conn, ctx, mapping_id)}


@router.put("/mappings/{mapping_id}/spec")
def save_spec(mapping_id: uuid.UUID, body: SpecIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    _structure_or_422(body.spec)
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        workspace_id = m["workspace_id"]
        body.spec = pin_or_422(conn, ctx, m["project_id"], body.spec)   # M50
    # A datatype mismatch or a column name conflict stops the save (other, unfinished work may still be saved as a draft).
    # Checked here with no transaction open, because validating may connect to a database.
    blockers = save_blockers(_validate(ctx, workspace_id, body.spec)["errors"])
    if blockers:
        raise HTTPException(422, {"message": "the mapping cannot be saved until these are resolved", "errors": blockers})
    with tenant_tx(ctx) as conn:
        _mapping(conn, ctx, mapping_id)
        # serialise concurrent saves of the same mapping
        conn.execute("SELECT 1 FROM mappings WHERE id = %s AND organization_id = %s FOR UPDATE", (mapping_id, ctx.org_id))
        latest = _revision(conn, ctx, mapping_id)
        if body.base_revision is not None and body.base_revision != latest["revision"]:
            raise HTTPException(409, f"mapping changed: you started from revision {body.base_revision} but the latest is {latest['revision']}")
        new = latest["revision"] + 1
        conn.execute("INSERT INTO mapping_revisions (organization_id, mapping_id, revision, spec, note, created_by) VALUES (%s,%s,%s,%s,%s,%s)",
                     (ctx.org_id, mapping_id, new, Jsonb(body.spec), body.note, ctx.user_id))
        conn.execute("UPDATE mappings SET updated_at = now() WHERE id = %s AND organization_id = %s", (mapping_id, ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapping.save", "mapping", mapping_id, {"revision": new})
    return {"revision": new}


@router.get("/mappings/{mapping_id}/revisions")
def list_revisions(mapping_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _mapping(conn, ctx, mapping_id)
        return conn.execute("SELECT revision, note, created_by, created_at FROM mapping_revisions "
                            "WHERE mapping_id = %s AND organization_id = %s ORDER BY revision DESC", (mapping_id, ctx.org_id)).fetchall()


@router.post("/mappings/{mapping_id}/validate")
def validate_mapping(mapping_id: uuid.UUID, body: ValidateIn | None = None, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        rev = _revision(conn, ctx, mapping_id, body.revision if body else None)
    return {"revision": rev["revision"], **_validate(ctx, m["workspace_id"], rev["spec"])}


@router.post("/mappings/{mapping_id}/analyze")
def analyze_mapping(mapping_id: uuid.UUID, body: AnalyzeIn, ctx: Ctx = Depends(current_ctx)):
    """Checks an UNSAVED spec (nothing is stored) and returns the field names at every node, even when other parts are
    still incomplete. The designer uses this to offer column lists while you edit."""
    require(ctx, "asset.write")
    _structure_or_422(body.spec)
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
    return _validate(ctx, m["workspace_id"], body.spec)


@router.post("/mappings/{mapping_id}/preview")
def preview_mapping_node(mapping_id: uuid.UUID, body: PreviewIn, ctx: Ctx = Depends(current_ctx)):
    """Data Preview: the rows going into and coming out of one node of an UNSAVED draft, worked out on a sample of the sources.
    Read-only (no target is touched, no reject file is written, nothing is stored). It reads real data, so it needs the same
    permission as running a draft (asset.write), and every preview is written to the audit log (never the data itself)."""
    require(ctx, "asset.write")
    _structure_or_422(body.spec)
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
    result = preview_node(body.spec, body.node_id, DATA_ROOT, make_resolver(ctx, m["workspace_id"]), body.params,
                          rows=body.rows, sample_rows=body.sample_rows)     # outside any database transaction
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, "mapping.preview", "mapping", mapping_id,
              {"node": body.node_id, "node_type": result.get("type"), "ok": bool(result.get("ok")), "sample_rows": body.sample_rows})
    return result


@router.get("/functions")
def list_functions(sess: dict = Depends(current_session)):
    return {"functions": describe_functions(), "operators": [{"group": g, "symbols": sym, "help": h} for g, sym, h in OPERATOR_DOCS],
            "system_variables": [{"name": "$" + n, "type": t, "description": d} for n, t, d in SYSTEM_VARIABLE_DOCS]}


@router.post("/transformations/flatten/infer")
def flatten_infer(body: FlattenInferIn, ctx: Ctx = Depends(current_ctx)):
    """Describes the structure of sample JSON documents for the Flatten / Explode form: a tree to browse, the arrays found and
    suggested output columns (names follow the delimiter and prefix, types are worked out from the samples). Nothing is stored."""
    require(ctx, "asset.write")
    if len(json.dumps(body.samples, default=str)) > MAX_SAMPLE_BYTES:
        raise HTTPException(422, f"the samples are larger than {MAX_SAMPLE_BYTES // 1024 // 1024} MB: send fewer or smaller documents")
    try:
        return designer_view(body.samples, body.root, body.delimiter, body.prefix, body.explode, body.max_depth)
    except JsonPathError as exc:
        raise HTTPException(422, str(exc))


@router.post("/transformations/web_service/test")
def web_service_test(body: WebServiceTestIn, ctx: Ctx = Depends(current_ctx)):
    """Test API of the Web Service transformation: sends ONE real request built from the unsaved settings and a sample row, and describes the answer
    (status, preview, the fields found in it). Nothing is saved or changed in the mapping. Needs asset.write, because it makes the server send a request;
    a request that may change data (anything but GET) is only sent when confirm_unsafe is true. The address policy of a run applies (no metadata
    services; private addresses only when the administrator allows them). Every test is audited (method and host, never values or credentials)."""
    require(ctx, "asset.write")
    if len(json.dumps(body.config, default=str)) > MAX_SAMPLE_BYTES:
        raise HTTPException(422, "the configuration is too large")
    result = run_web_service_test(body.config, body.sample, body.params, body.field_types, body.confirm_unsafe, declared_params=body.declared_params)
    from urllib.parse import urlsplit
    host = (urlsplit(str((result.get("request") or {}).get("url") or "")).hostname or "")
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, "webservice.test", "transformation", None,
              {"method": body.config.get("method"), "host": host, "ok": bool(result.get("ok")), "status": (result.get("response") or {}).get("status"),
               "sent": result.get("request") is not None})
    return result


@router.post("/mappings/{mapping_id}/publish", status_code=201)
def publish_mapping(mapping_id: uuid.UUID, body: PublishIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        rev = _revision(conn, ctx, mapping_id, body.revision)
    check = _validate(ctx, m["workspace_id"], rev["spec"])
    if not check["valid"]:
        raise HTTPException(422, {"message": "only a valid mapping can be published", "errors": check["errors"]})
    with tenant_tx(ctx) as conn:
        try:
            v = conn.execute("INSERT INTO mapping_versions (organization_id, mapping_id, revision_id, label, published_by) VALUES (%s,%s,%s,%s,%s) "
                             "RETURNING id, label, published_at", (ctx.org_id, mapping_id, rev["id"], body.label, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, f"version label {body.label!r} already exists for this mapping")
        audit(conn, ctx.org_id, ctx.user_id, "mapping.publish", "mapping", mapping_id, {"label": body.label, "revision": rev["revision"]})
    return {**v, "revision": rev["revision"]}


@router.post("/mappings/{mapping_id}/run")
def run_mapping(mapping_id: uuid.UUID, body: RunIn | None = None, ctx: Ctx = Depends(current_ctx)):
    body = body or RunIn()
    # Published versions: anyone allowed to run (run.execute). Unpublished drafts: designers (asset.write).
    require(ctx, "asset.write" if body.draft else "run.execute")
    with tenant_tx(ctx) as conn:
        m = _mapping(conn, ctx, mapping_id)
        if body.draft:
            rev, version_id, label = _revision(conn, ctx, mapping_id), None, None
        else:
            sql = ("SELECT v.id AS version_id, v.label, r.id, r.revision, r.spec FROM mapping_versions v "
                   "JOIN mapping_revisions r ON r.id = v.revision_id AND r.organization_id = v.organization_id "
                   "WHERE v.mapping_id = %s AND v.organization_id = %s")
            args = [mapping_id, ctx.org_id]
            if body.version:
                sql += " AND v.label = %s"
                args.append(body.version)
            row = conn.execute(sql + " ORDER BY v.published_at DESC LIMIT 1", args).fetchone()
            if not row:
                raise HTTPException(404 if body.version else 409,
                                    f"version {body.version!r} not found" if body.version else "this mapping has no published version yet: publish one, or run with draft=true")
            rev, version_id, label = row, row["version_id"], row["label"]
    return execute_run(ctx, m["workspace_id"], mapping_id, rev, version_id, label, body.params)


def execute_run(ctx: Ctx, workspace_id, mapping_id, rev, version_id, label, params, task_id=None, settings_override=None):
    """Record a run, execute the engine OUTSIDE any open database transaction, record the outcome.
    Shared by 'run a mapping' and 'run a session'. settings_override (from a session) changes error handling for this run only."""
    spec = rev["spec"]
    if settings_override:
        spec = copy.deepcopy(spec)
        spec["settings"] = {**(spec.get("settings") or {}), **settings_override}
    with tenant_tx(ctx) as conn:
        ex = conn.execute("INSERT INTO executions (organization_id, mapping_id, revision_id, version_id, task_id, status, params, started_by) "
                          "VALUES (%s,%s,%s,%s,%s,'running',%s,%s) RETURNING id, started_at",
                          (ctx.org_id, mapping_id, rev["id"], version_id, task_id, Jsonb(params), ctx.user_id)).fetchone()
    try:
        result = run_spec(spec, params, DATA_ROOT, connections=make_resolver(ctx, workspace_id))
    except Exception as exc:  # the engine should not raise, but a run must always end in a recorded state
        result = {"status": "failed", "phase": "execution", "error": f"{type(exc).__name__}: {exc}"}
    status = result.get("status") if result.get("status") in STATUSES else "failed"
    with tenant_tx(ctx) as conn:
        conn.execute("UPDATE executions SET status = %s, result = %s, finished_at = now() WHERE id = %s AND organization_id = %s",
                     (status, Jsonb(result, dumps=lambda o: json.dumps(o, default=str)), ex["id"], ctx.org_id))
        audit(conn, ctx.org_id, ctx.user_id, "mapping.run", "execution", ex["id"],
              {"mapping_id": str(mapping_id), "revision": rev["revision"], "version": label, "status": status,
               **({"session_id": str(task_id)} if task_id else {})})
    return {"execution_id": ex["id"], "status": status, "revision": rev["revision"], "version": label,
            "session_id": task_id, "result": result}


@router.get("/executions")
def list_executions(mapping_id: uuid.UUID | None = Query(default=None), project_id: uuid.UUID | None = Query(default=None),
                    session_id: uuid.UUID | None = Query(default=None), limit: int = Query(default=50, ge=1, le=200),
                    ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.view")
    sql = ("SELECT e.id, e.mapping_id, m.name AS mapping_name, e.task_id AS session_id, t.name AS session_name, r.revision, v.label AS version, "
           "e.status, e.started_by, e.started_at, e.finished_at "
           "FROM executions e JOIN mappings m ON m.id = e.mapping_id AND m.organization_id = e.organization_id "
           "LEFT JOIN mapping_tasks t ON t.id = e.task_id AND t.organization_id = e.organization_id "
           "JOIN mapping_revisions r ON r.id = e.revision_id AND r.organization_id = e.organization_id "
           "LEFT JOIN mapping_versions v ON v.id = e.version_id AND v.organization_id = e.organization_id "
           "WHERE e.organization_id = %s")
    args = [ctx.org_id]
    if mapping_id:
        sql += " AND e.mapping_id = %s"
        args.append(mapping_id)
    if project_id:
        sql += " AND m.project_id = %s"
        args.append(project_id)
    if session_id:
        sql += " AND e.task_id = %s"
        args.append(session_id)
    with tenant_tx(ctx) as conn:
        return conn.execute(sql + " ORDER BY e.started_at DESC LIMIT %s", args + [limit]).fetchall()


@router.get("/executions/{execution_id}")
def get_execution(execution_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.view")
    with tenant_tx(ctx) as conn:
        row = conn.execute("SELECT e.id, e.mapping_id, e.task_id AS session_id, t.name AS session_name, r.revision, v.label AS version, e.status, e.params, e.result, "
                           "e.started_by, e.started_at, e.finished_at "
                           "FROM executions e JOIN mapping_revisions r ON r.id = e.revision_id AND r.organization_id = e.organization_id "
                           "LEFT JOIN mapping_tasks t ON t.id = e.task_id AND t.organization_id = e.organization_id "
                           "LEFT JOIN mapping_versions v ON v.id = e.version_id AND v.organization_id = e.organization_id "
                           "WHERE e.id = %s AND e.organization_id = %s", (execution_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "execution not found")
    return row
