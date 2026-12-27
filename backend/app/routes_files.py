"""M46: File Explorer API over engine.workspace_files. Paths are relative to a configured root; absolute server paths are never returned."""
import os
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from engine import workspace_files as wf

from .deps import Ctx, audit, current_ctx, require, tenant_tx

router = APIRouter(prefix="/api/v1/files")


def _ws(ctx: Ctx, write=False) -> wf.Workspace:
    require(ctx, "files.write" if write else "files.read")
    allowed = {x.strip() for x in os.environ.get("DFX_WORKSPACE_ORG_IDS", "").split(",") if x.strip()}
    if allowed and str(ctx.org_id) not in allowed:
        raise HTTPException(403, "the server's files are not shared with this organisation")
    return wf.Workspace(wf.roots())


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except wf.FileError as exc:
        raise HTTPException(exc.status, str(exc))
    except OSError as exc:                                   # the message of an OSError holds the server path: only its type is shown
        raise HTTPException(422, f"the file operation failed: {exc.strerror or type(exc).__name__}")


def _audit(ctx, action, root, path, **extra):
    with tenant_tx(ctx) as conn:
        audit(conn, ctx.org_id, ctx.user_id, action, "file", None, {"root": root, "path": path, **extra})


@router.get("/roots")
def list_roots(ctx: Ctx = Depends(current_ctx)):
    ws = _ws(ctx)
    return {"roots": [n for n, p in ws.roots.items() if p.is_dir()], "can_write": "files.write" in ctx.permissions,
            "limits": {"edit": wf.MAX_EDIT, "upload": wf.MAX_UPLOAD}}


@router.get("/list")
def list_folder(root: str, path: str = Query(default="", max_length=1000), ctx: Ctx = Depends(current_ctx)):
    return _run(_ws(ctx).list, root, path)


@router.get("/search")
def search(root: str, q: str = Query(min_length=1, max_length=100), ctx: Ctx = Depends(current_ctx)):
    return _run(_ws(ctx).search, root, q)


@router.get("/content")
def read(root: str, path: str = Query(min_length=1, max_length=1000), ctx: Ctx = Depends(current_ctx)):
    return _run(_ws(ctx).read, root, path)


class Target(BaseModel):
    root: str
    path: str = Field(min_length=1, max_length=1000)


class SaveIn(Target):
    content: str = Field(max_length=wf.MAX_EDIT)
    etag: str | None = None
    create: bool = False


@router.put("/content")
def save(body: SaveIn, ctx: Ctx = Depends(current_ctx)):
    out = _run(_ws(ctx, True).write, body.root, body.path, body.content, body.etag, body.create)
    _audit(ctx, "file.create" if body.create else "file.save", body.root, body.path, size=out["size"])
    return out


@router.post("/folder", status_code=201)
def mkdir(body: Target, ctx: Ctx = Depends(current_ctx)):
    _run(_ws(ctx, True).mkdir, body.root, body.path)
    _audit(ctx, "file.mkdir", body.root, body.path)
    return {"ok": True}


class TransferIn(Target):
    to: str = Field(min_length=1, max_length=1000)


@router.post("/copy")
def copy(body: TransferIn, ctx: Ctx = Depends(current_ctx)):
    _run(_ws(ctx, True).transfer, body.root, body.path, body.to)
    _audit(ctx, "file.copy", body.root, body.path, to=body.to)
    return {"ok": True}


@router.post("/move")
def move(body: TransferIn, ctx: Ctx = Depends(current_ctx)):
    _run(_ws(ctx, True).transfer, body.root, body.path, body.to, move=True)
    _audit(ctx, "file.move", body.root, body.path, to=body.to)
    return {"ok": True}


class DeleteIn(Target):
    recursive: bool = False


@router.post("/delete")
def delete(body: DeleteIn, ctx: Ctx = Depends(current_ctx)):
    _run(_ws(ctx, True).delete, body.root, body.path, body.recursive)
    _audit(ctx, "file.delete", body.root, body.path, recursive=body.recursive)
    return {"ok": True}


@router.put("/upload")
async def upload(request: Request, root: str, path: str = Query(min_length=1, max_length=1000), overwrite: bool = False, ctx: Ctx = Depends(current_ctx)):
    """The request body is the file (no multipart dependency). The size is checked while it arrives."""
    ws = _ws(ctx, True)
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > wf.MAX_UPLOAD:
            raise HTTPException(413, "uploads are limited to 25 MB")
    _run(ws.upload, root, path, bytes(data), overwrite)
    _audit(ctx, "file.upload", root, path, size=len(data))
    return {"ok": True, "size": len(data)}


@router.get("/download")
def download(root: str, path: str = Query(min_length=1, max_length=1000), ctx: Ctx = Depends(current_ctx)):
    file = _run(_ws(ctx).resolve, root, path)
    if not file.is_file():
        raise HTTPException(422, "only files can be downloaded")
    _audit(ctx, "file.download", root, path)
    return FileResponse(file, media_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.name)}"})
