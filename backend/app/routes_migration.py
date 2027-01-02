"""Migration Studio (M51, first version): analyse and convert PowerCenter XML. Uploads are not stored."""
import re, uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from engine.migration import convert, params, parse_exports
from engine.migration.workflows import convert_workflow, workflow_spec
from .deps import Ctx, current_ctx, require
from .routes_mappings import MappingIn, create_mapping
from .routes_sessions import SessionIn, create_session
from .routes_workflows import WorkflowIn, create_workflow

router = APIRouter(prefix="/api/v1")

class Upload(BaseModel):
    name: str
    content: str = Field(max_length=20_000_000)

class MigrationIn(BaseModel):
    files: list[Upload] = Field(min_length=1, max_length=50)
    params: list[Upload] = Field(default_factory=list, max_length=200)
    scripts: list[str] = Field(default_factory=list, max_length=200)      # file names only; not converted
    procedures: list[str] = Field(default_factory=list, max_length=200)
    mappings: list[str] = []
    workflows: list[str] = []

def _analyse(body):
    try:
        ir = parse_exports([(f.name, re.sub(r"^\ufeff?\s*<\?xml[^>]*\?>", "", f.content)) for f in body.files])
        files, clashes = [(f.name, f.content) for f in body.params], set()
        def values(mapping):
            found, bad = params.for_mapping(files, ir, mapping)
            clashes.update(bad)
            return found
        report = convert(ir, values=values)
        if clashes:
            report["warnings"].append("values differ between runs, not applied: " + ", ".join(sorted(clashes)))
        for label, names in (("shell script", body.scripts), ("stored procedure", body.procedures)):
            report["warnings"] += [f"{label} {n}: received but NOT converted" for n in names]
        report["workflows"] = {n: convert_workflow(w, ir, report["specs"]) for n, w in ir["workflows"].items()}
        return ir, report
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc))

@router.post("/projects/{project_id}/migration/powercenter/analyze")
def analyze(project_id: uuid.UUID, body: MigrationIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    ir, report = _analyse(body)
    kinds = ("mappings", "mapplets", "sessions", "worklets", "workflows")
    return {"counts": {k: len(ir[k]) for k in kinds}, "mappings": report["mappings"], "missing": report["missing"],
            "warnings": report["warnings"], "not_converted": report["not_converted"], "specs": report["specs"], "workflows": {n: why or "Convertible" for n, (_, why) in report["workflows"].items()},
            "transforms": {n: [{"name": i, "type": x["type"]} for i, x in m["instances"].items()] for n, m in ir["mappings"].items()}}

@router.post("/projects/{project_id}/migration/powercenter/convert")
def create(project_id: uuid.UUID, body: MigrationIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    report = _analyse(body)[1]
    specs, made_ids = report["specs"], {}
    results = []
    for name in body.mappings:
        if name not in specs:
            results.append({"name": name, "error": "not convertible"})
            continue
        try:
            made = create_mapping(project_id, MappingIn(name=name, description="Imported from PowerCenter; review before running", spec=specs[name]), ctx)
            made_ids[name] = made["id"]
            results.append({"name": name, "id": str(made["id"])})
        except HTTPException as exc:
            results.append({"name": name, "error": str(exc.detail)})
    for name in body.workflows:
        sessions, why = report["workflows"].get(name, (None, "not found"))
        if why or any(s["mapping"] not in made_ids for s in sessions):
            results.append({"name": name, "error": why or "save its mappings in the same request"})
            continue
        try:
            ids = {s["task"]: str(create_session(project_id, SessionIn(mapping_id=made_ids[s["mapping"]], name=s["task"]), ctx)["id"]) for s in sessions}
            create_workflow(project_id, WorkflowIn(name=name, spec=workflow_spec(sessions, ids)), ctx)
            results.append({"name": name, "workflow": True})
        except HTTPException as exc:
            results.append({"name": name, "error": str(exc.detail)})
    return {"results": results}
