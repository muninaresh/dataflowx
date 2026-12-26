"""Sessions (mapping tasks): a mapping plus how to run it: pinned version, parameter values, error handling.
One mapping can serve development, test and production through different sessions."""
import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .deps import Ctx, audit, current_ctx, require, tenant_tx
from .routes_assets import _project_or_404
from .routes_mappings import execute_run

router = APIRouter(prefix="/api/v1")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class SessionIn(BaseModel):
    folder_id: uuid.UUID | None = None
    mapping_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,32}$")  # None = latest published
    params: dict[str, str | int | float | bool] = Field(default_factory=dict)
    error_policy: Literal["reject", "fail"] | None = None
    max_errors: int | None = Field(default=None, ge=0, le=1_000_000_000)


class SessionUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    params: dict[str, str | int | float | bool] = Field(default_factory=dict)
    error_policy: Literal["reject", "fail"] | None = None
    max_errors: int | None = Field(default=None, ge=0, le=1_000_000_000)


def _check_params(params: dict) -> None:
    if len(params) > 50:
        raise HTTPException(422, "a session can set at most 50 parameters")
    for k, v in params.items():
        if not _NAME.match(k):
            raise HTTPException(422, f"parameter name {k!r} is not valid")
        if len(str(v)) > 500:
            raise HTTPException(422, f"value of parameter {k!r} is too long")


def _load(conn, ctx, session_id):
    row = conn.execute(
        "SELECT t.id, t.project_id, t.folder_id, t.name, t.description, t.mapping_id, m.name AS mapping_name, t.version_label, t.params, "
        "t.error_policy, t.max_errors, t.created_at, t.updated_at, p.workspace_id "
        "FROM mapping_tasks t JOIN mappings m ON m.id = t.mapping_id AND m.organization_id = t.organization_id "
        "JOIN projects p ON p.id = t.project_id AND p.organization_id = t.organization_id "
        "WHERE t.id = %s AND t.organization_id = %s", (session_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "session not found")
    return row


def _version_row(conn, ctx, mapping_id, label):
    """The published version a run would use: the pinned label, or the latest published."""
    sql = ("SELECT v.id AS version_id, v.label, r.id, r.revision, r.spec FROM mapping_versions v "
           "JOIN mapping_revisions r ON r.id = v.revision_id AND r.organization_id = v.organization_id "
           "WHERE v.mapping_id = %s AND v.organization_id = %s")
    args = [mapping_id, ctx.org_id]
    if label:
        sql += " AND v.label = %s"
        args.append(label)
    return conn.execute(sql + " ORDER BY v.published_at DESC LIMIT 1", args).fetchone()


def _check_mapping_and_version(conn, ctx, project_id, mapping_id, version):
    if not conn.execute("SELECT 1 FROM mappings WHERE id = %s AND project_id = %s AND organization_id = %s AND deleted_at IS NULL",
                        (mapping_id, project_id, ctx.org_id)).fetchone():
        raise HTTPException(422, "mapping not found in this project")
    if version and not conn.execute("SELECT 1 FROM mapping_versions WHERE mapping_id = %s AND label = %s AND organization_id = %s",
                                    (mapping_id, version, ctx.org_id)).fetchone():
        raise HTTPException(422, f"this mapping has no published version {version!r}")


@router.post("/projects/{project_id}/sessions", status_code=201)
def create_session(project_id: uuid.UUID, body: SessionIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    _check_params(body.params)
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        if body.folder_id and not conn.execute("SELECT 1 FROM folders WHERE id = %s AND project_id = %s AND organization_id = %s",
                                               (body.folder_id, project_id, ctx.org_id)).fetchone():
            raise HTTPException(422, "folder not found in this project")
        _check_mapping_and_version(conn, ctx, project_id, body.mapping_id, body.version)
        try:
            row = conn.execute(
                "INSERT INTO mapping_tasks (organization_id, project_id, folder_id, name, description, mapping_id, version_label, params, error_policy, max_errors, created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, project_id, folder_id, name, mapping_id, version_label, created_at",
                (ctx.org_id, project_id, body.folder_id, body.name.strip(), body.description, body.mapping_id, body.version,
                 Jsonb(body.params), body.error_policy, body.max_errors, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a session with this name already exists in this folder")
        except ForeignKeyViolation:
            raise HTTPException(422, "mapping, folder or version not found")
        audit(conn, ctx.org_id, ctx.user_id, "session.create", "session", row["id"], {"name": row["name"], "mapping_id": str(body.mapping_id)})
    return row


@router.get("/projects/{project_id}/sessions")
def list_sessions(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        return conn.execute(
            "SELECT t.id, t.folder_id, t.name, t.description, t.mapping_id, m.name AS mapping_name, t.version_label, t.updated_at, "
            "(SELECT e.status FROM executions e WHERE e.task_id = t.id AND e.organization_id = t.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_status, "
            "(SELECT e.started_at FROM executions e WHERE e.task_id = t.id AND e.organization_id = t.organization_id ORDER BY e.started_at DESC LIMIT 1) AS last_run_at, "
            # M44: the mapping version a run of this session would use (the pinned one, else the latest); null = not published
            "(SELECT v.label FROM mapping_versions v WHERE v.mapping_id = t.mapping_id AND v.organization_id = t.organization_id "
            "AND (t.version_label IS NULL OR v.label = t.version_label) ORDER BY v.published_at DESC LIMIT 1) AS published_label "
            "FROM mapping_tasks t JOIN mappings m ON m.id = t.mapping_id AND m.organization_id = t.organization_id "
            "WHERE t.project_id = %s AND t.organization_id = %s ORDER BY t.name", (project_id, ctx.org_id)).fetchall()


@router.get("/sessions/{session_id}")
def get_session(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        t = _load(conn, ctx, session_id)
        # parameters the mapping declares, from the version this session would run (else the newest draft, for information)
        vrow = _version_row(conn, ctx, t["mapping_id"], t["version_label"])
        source = "published version" if vrow else "draft (no published version yet)"
        spec = vrow["spec"] if vrow else conn.execute(
            "SELECT spec FROM mapping_revisions WHERE mapping_id = %s AND organization_id = %s ORDER BY revision DESC LIMIT 1",
            (t["mapping_id"], ctx.org_id)).fetchone()["spec"]
        declared = [{"name": p.get("name"), "type": p.get("type", "string"), "default": p.get("default")}
                    for p in (spec.get("parameters") or []) if isinstance(p, dict) and p.get("name")]
        versions = conn.execute("SELECT label, published_at FROM mapping_versions WHERE mapping_id = %s AND organization_id = %s ORDER BY published_at DESC",
                                (t["mapping_id"], ctx.org_id)).fetchall()
    return {**t, "declared_parameters": declared, "parameters_source": source, "versions": versions}


@router.put("/sessions/{session_id}")
def update_session(session_id: uuid.UUID, body: SessionUpdate, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    _check_params(body.params)
    with tenant_tx(ctx) as conn:
        t = _load(conn, ctx, session_id)
        _check_mapping_and_version(conn, ctx, t["project_id"], t["mapping_id"], body.version)
        try:
            conn.execute("UPDATE mapping_tasks SET name = %s, description = %s, version_label = %s, params = %s, error_policy = %s, max_errors = %s, updated_at = now() "
                         "WHERE id = %s AND organization_id = %s",
                         (body.name.strip(), body.description, body.version, Jsonb(body.params), body.error_policy, body.max_errors, session_id, ctx.org_id))
        except UniqueViolation:
            raise HTTPException(409, "a session with this name already exists in this folder")
        audit(conn, ctx.org_id, ctx.user_id, "session.update", "session", session_id, {"name": body.name.strip(), "version": body.version})
    return {"id": session_id, "name": body.name.strip()}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.delete")
    with tenant_tx(ctx) as conn:
        t = _load(conn, ctx, session_id)
        used = conn.execute(                      # M41: a workflow that runs this session would be left with nothing to run
            "SELECT w.name FROM workflows w JOIN LATERAL (SELECT spec FROM workflow_revisions r WHERE r.workflow_id = w.id "
            "AND r.organization_id = w.organization_id ORDER BY revision DESC LIMIT 1) latest ON true "
            "WHERE w.organization_id = %s AND w.project_id = %s AND w.deleted_at IS NULL "
            "AND jsonb_path_exists(latest.spec, '$.nodes[*].config.session_id ? (@ == $sid)', jsonb_build_object('sid', %s::text)) ORDER BY w.name",
            (ctx.org_id, t["project_id"], str(session_id))).fetchall()
        if used:
            raise HTTPException(409, {"message": "this session cannot be deleted yet",
                                      "errors": [f"it is run by workflow {', '.join(w['name'] for w in used[:5])}: change the workflow first"]})
        conn.execute("DELETE FROM mapping_tasks WHERE id = %s AND organization_id = %s", (session_id, ctx.org_id))  # run history is kept
        audit(conn, ctx.org_id, ctx.user_id, "session.delete", "session", session_id, {"name": t["name"]})


@router.post("/sessions/{session_id}/run")
def run_session(session_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "run.execute")
    with tenant_tx(ctx) as conn:
        t = _load(conn, ctx, session_id)
        row = _version_row(conn, ctx, t["mapping_id"], t["version_label"])
        if not row:
            raise HTTPException(409, "the mapping has no published version yet: publish one in the designer first")
    override = {k: v for k, v in (("error_policy", t["error_policy"]), ("max_errors", t["max_errors"])) if v is not None}
    return execute_run(ctx, t["workspace_id"], t["mapping_id"], row, row["version_id"], row["label"], dict(t["params"]),
                       task_id=session_id, settings_override=override or None)
