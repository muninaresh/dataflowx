"""Migration Studio (M51, first version): analyse and convert PowerCenter XML. Uploads are not stored."""
import re, uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from engine.migration import convert, parse_exports
from .deps import Ctx, current_ctx, require
from .routes_mappings import MappingIn, create_mapping

router = APIRouter(prefix="/api/v1")

class Upload(BaseModel):
    name: str
    content: str = Field(max_length=20_000_000)

class MigrationIn(BaseModel):
    files: list[Upload] = Field(min_length=1, max_length=50)
    mappings: list[str] = []

def _analyse(body):
    try:
        ir = parse_exports([(f.name, re.sub(r"^\ufeff?\s*<\?xml[^>]*\?>", "", f.content)) for f in body.files])
        return ir, convert(ir)
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc))

@router.post("/projects/{project_id}/migration/powercenter/analyze")
def analyze(project_id: uuid.UUID, body: MigrationIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    ir, report = _analyse(body)
    kinds = ("mappings", "mapplets", "sessions", "worklets", "workflows")
    return {"counts": {k: len(ir[k]) for k in kinds}, "mappings": report["mappings"], "missing": report["missing"],
            "warnings": report["warnings"], "not_converted": report["not_converted"]}

@router.post("/projects/{project_id}/migration/powercenter/convert")
def create(project_id: uuid.UUID, body: MigrationIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    specs = _analyse(body)[1]["specs"]
    results = []
    for name in body.mappings:
        if name not in specs:
            results.append({"name": name, "error": "not convertible"})
            continue
        try:
            made = create_mapping(project_id, MappingIn(name=name, description="Imported from PowerCenter; review before running", spec=specs[name]), ctx)
            results.append({"name": name, "id": str(made["id"])})
        except HTTPException as exc:
            results.append({"name": name, "error": str(exc.detail)})
    return {"results": results}
