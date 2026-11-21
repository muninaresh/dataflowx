"""Workspaces, projects, folders, audit log, and the development-only engine run."""
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from pydantic import BaseModel, Field

from engine.runner import run_spec

from .deps import Ctx, audit, current_ctx, require, tenant_tx
from .routes_connections import make_resolver

router = APIRouter(prefix="/api/v1")
DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ProjectIn(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None


class RunRequest(BaseModel):
    spec: dict
    params: dict = Field(default_factory=dict)
    workspace_id: uuid.UUID | None = None  # needed when the mapping uses named connections


@router.get("/workspaces")
def list_workspaces(ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        return conn.execute("SELECT id, name, created_at FROM workspaces WHERE organization_id = %s ORDER BY name",
                            (ctx.org_id,)).fetchall()


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")  # client workspaces are an administrative boundary
    with tenant_tx(ctx) as conn:
        try:
            row = conn.execute("INSERT INTO workspaces (organization_id, name) VALUES (%s,%s) RETURNING id, name, created_at",
                               (ctx.org_id, body.name.strip())).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a workspace with this name already exists")
        audit(conn, ctx.org_id, ctx.user_id, "workspace.create", "workspace", row["id"], {"name": row["name"]})
    return row


@router.get("/projects")
def list_projects(workspace_id: uuid.UUID | None = Query(default=None), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        sql = ("SELECT p.id, p.workspace_id, p.name, p.description, p.owner_user_id, p.created_at, p.updated_at, "
               "(SELECT count(*) FROM mappings m WHERE m.project_id = p.id AND m.organization_id = p.organization_id) AS mapping_count "
               "FROM projects p WHERE p.organization_id = %s")
        args = [ctx.org_id]
        if workspace_id:
            sql += " AND p.workspace_id = %s"
            args.append(workspace_id)
        return conn.execute(sql + " ORDER BY p.name", args).fetchall()


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        try:
            row = conn.execute(
                "INSERT INTO projects (organization_id, workspace_id, name, description, owner_user_id) "
                "VALUES (%s,%s,%s,%s,%s) RETURNING id, workspace_id, name, description, created_at",
                (ctx.org_id, body.workspace_id, body.name.strip(), body.description, ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a project with this name already exists in the workspace")
        except ForeignKeyViolation:
            raise HTTPException(422, "workspace not found")
        audit(conn, ctx.org_id, ctx.user_id, "project.create", "project", row["id"], {"name": row["name"]})
    return row


def _project_or_404(conn, ctx, project_id):
    if not conn.execute("SELECT 1 FROM projects WHERE id = %s AND organization_id = %s", (project_id, ctx.org_id)).fetchone():
        raise HTTPException(404, "project not found")


@router.get("/projects/{project_id}/folders")
def list_folders(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        return conn.execute("SELECT id, parent_id, name, created_at FROM folders WHERE organization_id = %s AND project_id = %s ORDER BY name",
                            (ctx.org_id, project_id)).fetchall()


@router.post("/projects/{project_id}/folders", status_code=201)
def create_folder(project_id: uuid.UUID, body: FolderIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        if body.parent_id and not conn.execute(
                "SELECT 1 FROM folders WHERE id = %s AND project_id = %s AND organization_id = %s",
                (body.parent_id, project_id, ctx.org_id)).fetchone():
            raise HTTPException(422, "parent folder not found in this project")
        try:
            row = conn.execute(
                "INSERT INTO folders (organization_id, project_id, parent_id, name, owner_user_id) "
                "VALUES (%s,%s,%s,%s,%s) RETURNING id, parent_id, name, created_at",
                (ctx.org_id, project_id, body.parent_id, body.name.strip(), ctx.user_id)).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "a folder with this name already exists here")
        audit(conn, ctx.org_id, ctx.user_id, "folder.create", "folder", row["id"], {"name": row["name"], "project_id": str(project_id)})
    return row


@router.get("/audit")
def list_audit(limit: int = Query(default=50, ge=1, le=500), ctx: Ctx = Depends(current_ctx)):
    require(ctx, "admin.users")
    with tenant_tx(ctx) as conn:
        return conn.execute(
            "SELECT id, actor_user_id, action, object_type, object_id, detail, occurred_at FROM audit_events "
            "WHERE organization_id = %s ORDER BY id DESC LIMIT %s", (ctx.org_id, limit)).fetchall()


@router.post("/dev/run")
def dev_run(req: RunRequest, ctx: Ctx = Depends(current_ctx)):
    """DEVELOPMENT ONLY. Runs a spec against files under DATAFLOWX_DATA_ROOT, which is shared by
    all organisations until per-workspace storage exists. Requires login and run.execute."""
    require(ctx, "run.execute")
    result = run_spec(req.spec, req.params, DATA_ROOT, connections=make_resolver(ctx, req.workspace_id))
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, "run.dev", "run", None,
              {"status": result.get("status"), "run_id": result.get("run_id")})
    return result
