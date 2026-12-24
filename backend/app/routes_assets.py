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
               "(SELECT count(*) FROM mappings m WHERE m.project_id = p.id AND m.organization_id = p.organization_id AND m.deleted_at IS NULL) AS mapping_count "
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


def project_dependencies(conn, ctx, project_id) -> dict:
    """What is inside a project. A project can only be deleted when it is completely empty: nothing is ever deleted behind the user's back.
    Mappings that were deleted earlier are only hidden (their revisions and the run history point at them and are kept), so they keep the project alive too."""
    args = (ctx.org_id, project_id)
    folders = conn.execute("SELECT id, name FROM folders WHERE organization_id = %s AND project_id = %s ORDER BY name", args).fetchall()
    mappings = conn.execute("SELECT id, name FROM mappings WHERE organization_id = %s AND project_id = %s AND deleted_at IS NULL ORDER BY name", args).fetchall()
    sessions = conn.execute("SELECT id, name FROM mapping_tasks WHERE organization_id = %s AND project_id = %s ORDER BY name", args).fetchall()
    removed = conn.execute("SELECT count(*) AS n FROM mappings WHERE organization_id = %s AND project_id = %s AND deleted_at IS NOT NULL", args).fetchone()["n"]
    workflows = conn.execute("SELECT id, name FROM workflows WHERE organization_id = %s AND project_id = %s AND deleted_at IS NULL ORDER BY name", args).fetchall()
    removed_wf = conn.execute("SELECT count(*) AS n FROM workflows WHERE organization_id = %s AND project_id = %s AND deleted_at IS NOT NULL", args).fetchone()["n"]
    parts = [f"{len(rows)} {noun}{'s' if len(rows) != 1 else ''}" for rows, noun in ((folders, "folder"), (mappings, "mapping"), (sessions, "session"), (workflows, "workflow")) if rows]
    blockers = []
    if parts:
        blockers.append(f"the project is not empty: it contains {', '.join(parts)}. Move or delete {'it' if sum(len(x) for x in (folders, mappings, sessions, workflows)) == 1 else 'them'} first")
    if removed:
        blockers.append(f"{removed} mapping{'s' if removed != 1 else ''} deleted earlier {'keep' if removed != 1 else 'keeps'} their revisions and run history in this project, "
                        "so the project is kept as well (nothing is deleted behind your back)")
    if removed_wf:
        blockers.append(f"{removed_wf} workflow{'s' if removed_wf != 1 else ''} deleted earlier {'keep' if removed_wf != 1 else 'keeps'} their revisions and run history in this project, "
                        "so the project is kept as well")
    return {"folders": folders, "mappings": mappings, "sessions": sessions, "workflows": workflows, "removed_mappings": removed, "blockers": blockers, "can_delete": not blockers}


@router.get("/projects/{project_id}/dependencies")
def get_project_dependencies(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        p = conn.execute("SELECT id, name FROM projects WHERE id = %s AND organization_id = %s", (project_id, ctx.org_id)).fetchone()
        return {"id": p["id"], "name": p["name"], **project_dependencies(conn, ctx, project_id)}


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Deletes an EMPTY project. Needs project.delete (org_admin). Folders, mappings (even deleted ones: their history is kept) and sessions must be gone first."""
    require(ctx, "project.delete")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        p = conn.execute("SELECT id, name, workspace_id FROM projects WHERE id = %s AND organization_id = %s FOR UPDATE", (project_id, ctx.org_id)).fetchone()
        dep = project_dependencies(conn, ctx, project_id)
        if dep["blockers"]:
            raise HTTPException(409, {"message": "this project cannot be deleted yet", "errors": dep["blockers"]})
        try:
            conn.execute("DELETE FROM projects WHERE id = %s AND organization_id = %s", (project_id, ctx.org_id))
        except ForeignKeyViolation:   # something was put in the project between the check and the delete
            raise HTTPException(409, {"message": "this project cannot be deleted yet", "errors": ["something was just added to the project"]})
        audit(conn, ctx.org_id, ctx.user_id, "project.delete", "project", project_id, {"name": p["name"], "workspace_id": str(p["workspace_id"])})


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


def _folder_or_404(conn, ctx, project_id, folder_id):
    row = conn.execute("SELECT id, name, parent_id FROM folders WHERE id = %s AND project_id = %s AND organization_id = %s",
                       (folder_id, project_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "folder not found")
    return row


def folder_dependencies(conn, ctx, project_id, folder_id) -> dict:
    """What is inside a folder. A folder can only be deleted when it is empty: nothing is ever deleted behind the user's back."""
    args = (ctx.org_id, project_id, folder_id)
    folders = conn.execute("SELECT id, name FROM folders WHERE organization_id = %s AND project_id = %s AND parent_id = %s ORDER BY name", args).fetchall()
    mappings = conn.execute("SELECT id, name FROM mappings WHERE organization_id = %s AND project_id = %s AND folder_id = %s AND deleted_at IS NULL ORDER BY name", args).fetchall()
    sessions = conn.execute("SELECT id, name FROM mapping_tasks WHERE organization_id = %s AND project_id = %s AND folder_id = %s ORDER BY name", args).fetchall()
    workflows = conn.execute("SELECT id, name FROM workflows WHERE organization_id = %s AND project_id = %s AND folder_id = %s AND deleted_at IS NULL ORDER BY name", args).fetchall()
    parts = [f"{len(rows)} {noun}{'s' if len(rows) != 1 else ''}" for rows, noun in ((folders, "subfolder"), (mappings, "mapping"), (sessions, "session"), (workflows, "workflow")) if rows]
    blockers = [f"the folder is not empty: it contains {', '.join(parts)}. Move or delete {'them' if sum(len(x) for x in (folders, mappings, sessions, workflows)) != 1 else 'it'} first"] if parts else []
    return {"folders": folders, "mappings": mappings, "sessions": sessions, "workflows": workflows, "blockers": blockers, "can_delete": not blockers}


@router.get("/projects/{project_id}/folders/{folder_id}/dependencies")
def get_folder_dependencies(project_id: uuid.UUID, folder_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        f = _folder_or_404(conn, ctx, project_id, folder_id)
        return {"id": f["id"], "name": f["name"], **folder_dependencies(conn, ctx, project_id, folder_id)}


@router.delete("/projects/{project_id}/folders/{folder_id}", status_code=204)
def delete_folder(project_id: uuid.UUID, folder_id: uuid.UUID, ctx: Ctx = Depends(current_ctx)):
    """Deletes an EMPTY folder (subfolders, mappings and sessions must be moved or deleted first)."""
    require(ctx, "asset.delete")
    with tenant_tx(ctx) as conn:
        _project_or_404(conn, ctx, project_id)
        f = _folder_or_404(conn, ctx, project_id, folder_id)
        conn.execute("SELECT 1 FROM folders WHERE id = %s AND organization_id = %s FOR UPDATE", (folder_id, ctx.org_id))
        dep = folder_dependencies(conn, ctx, project_id, folder_id)
        if dep["blockers"]:
            raise HTTPException(409, {"message": "this folder cannot be deleted yet", "errors": dep["blockers"]})
        try:
            conn.execute("DELETE FROM folders WHERE id = %s AND organization_id = %s", (folder_id, ctx.org_id))
        except ForeignKeyViolation:   # something was put in the folder between the check and the delete
            raise HTTPException(409, {"message": "this folder cannot be deleted yet", "errors": ["something was just added to the folder"]})
        audit(conn, ctx.org_id, ctx.user_id, "folder.delete", "folder", folder_id, {"name": f["name"], "project_id": str(project_id)})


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
