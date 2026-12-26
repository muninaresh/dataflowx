"""M45 AI Agent. Builder only: Analyser and Fixer have no routes until they are built.

Both POST routes answer with a stream of JSON lines: {"type": "progress", "text"} while working, then one
{"type": "result"} / {"type": "done"} / {"type": "error"} line."""
import json
import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.builder import llm, prompt

from . import builder_service as svc
from .builder_context import Catalog
from .deps import Ctx, audit, current_ctx, require, tenant_tx

router = APIRouter(prefix="/api/v1")
log = logging.getLogger("dataflowx.agent")
MAX_PLAN_BYTES = 256 * 1024


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatIn(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=40)
    plan: dict | None = None
    folder_id: uuid.UUID | None = None


class BuildIn(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=40)
    plan: dict
    folder_id: uuid.UUID | None = None
    publish: bool = False
    confirm: bool = False      # required when saved artifacts are overwritten or a target can lose data


def _project(ctx, project_id):
    with tenant_tx(ctx) as conn:
        row = conn.execute("SELECT id, name, workspace_id FROM projects WHERE id = %s AND organization_id = %s",
                           (project_id, ctx.org_id)).fetchone()
    if not row:
        raise HTTPException(404, "project not found")
    return row


def _clean_plan(plan):
    if plan and len(json.dumps(plan, default=str)) > MAX_PLAN_BYTES:
        raise HTTPException(422, "the plan is too large: start a new conversation")
    out = svc.empty_plan()
    for kind in svc.KINDS:
        items = (plan or {}).get(kind) or []
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise HTTPException(422, "the plan is not readable: start a new conversation")
        out[kind] = items
    return out


def _stream(events):
    def lines():
        try:
            for event in events:
                yield json.dumps(event, default=str) + "\n"
        except llm.LLMError as exc:
            yield json.dumps({"type": "error", "text": str(exc)}) + "\n"
        except HTTPException as exc:
            yield json.dumps({"type": "error", "text": str(exc.detail)}) + "\n"
        except Exception:
            log.exception("agent request failed")        # details stay on the server
            yield json.dumps({"type": "error", "text": "The Builder could not process this request. Rephrase it or start a new conversation."}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@router.get("/agent/status")
def agent_status(ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.read")
    return llm.status()


def _ask(system, messages):
    """The model's answer as a dict; one chance to repair unreadable JSON."""
    text = llm.complete(system, messages)
    try:
        return text, prompt.parse_reply(text)
    except ValueError:
        text = llm.complete(system, messages + [{"role": "assistant", "content": text or "(empty)"},
                                                {"role": "user", "content": "Answer again with only the JSON object described."}])
        try:
            return text, prompt.parse_reply(text)
        except ValueError:
            raise llm.LLMError("The AI answer was not in the expected form. Try rephrasing the request.")


def _chat(ctx, project, body, plan):
    messages = [m.model_dump() for m in body.messages]
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    yield {"type": "progress", "text": "Reading connections, tables and existing assets"}
    saved = svc.existing(ctx, project["id"])
    svc.verify_ids(plan, saved)
    reloaded = svc.refresh_changed(ctx, plan)
    catalog = Catalog(ctx, project["workspace_id"])
    wanted, loaded, definitions = set(), {}, []

    def context():
        sessions = [{"name": s["name"], "mapping": s["mapping_name"]} for s in saved["sessions"]]
        return {"project": {"name": project["name"], "connections": catalog.describe(user_text, wanted),
                            "saved_mappings": [m["name"] for m in saved["mappings"]], "saved_sessions": sessions,
                            "saved_workflows": [w["name"] for w in saved["workflows"]], "loaded_definitions": definitions},
                "plan": plan}

    yield {"type": "progress", "text": "Understanding your request"}
    for _round in range(3):
        system = prompt.system_prompt(context())
        text, answer = _ask(system, messages)
        more = False
        for item in answer["need_columns"]:
            key = (str(item.get("connection")), str(item.get("object")))
            if key not in wanted and catalog.columns(*key):
                wanted.add(key)
                more = True
        for kind, names in (("mappings", answer["need_mappings"]), ("workflows", answer["need_workflows"])):
            for name in names:
                rows = [x for x in saved[kind] if x["name"].lower() == name.strip().lower()]
                if len(rows) == 1 and (kind, name.strip().lower()) not in loaded:
                    definition = svc.load_definition(ctx, kind, rows[0])
                    loaded[(kind, name.strip().lower())] = definition
                    definitions.append({"kind": kind[:-1], **{k: v for k, v in definition.items() if k not in ("id", "revision")}})
                    more = True
        if not more:
            break
        yield {"type": "progress", "text": "Looking at more project details"}

    new_plan = svc.carry_identity(answer["plan"], plan, loaded) if answer["plan"] is not None else plan
    yield {"type": "progress", "text": "Checking the design against DataFlowX"}
    checked = svc.check_plan(ctx, project, new_plan, catalog, user_text, body.folder_id)
    if checked["errors"] and answer["plan"] is not None and not answer["questions"]:
        yield {"type": "progress", "text": "Correcting problems found by validation"}
        fix = "DataFlowX validation found these problems. Fix the plan, or ask me what is missing:\n" + "\n".join(checked["errors"][:20])
        try:
            _, second = _ask(system, messages + [{"role": "assistant", "content": text}, {"role": "user", "content": fix}])
        except llm.LLMError:
            second = None
        if second and second["plan"] is not None:
            answer = second
            new_plan = svc.carry_identity(second["plan"], new_plan, loaded)
            checked = svc.check_plan(ctx, project, new_plan, catalog, user_text, body.folder_id)

    questions = checked["questions"] + [q for q in answer["questions"] if q["text"]]
    pending = [p for p in checked["preview"] if p["action"] != "unchanged"]
    with tenant_tx(ctx) as conn:                 # what was asked is not stored; only that the Builder was used
        audit(conn, ctx.org_id, ctx.user_id, "agent.plan", "project", project["id"],
              {"provider": llm.status()["provider"], "artifacts": len(checked["preview"]), "errors": len(checked["errors"])})
    yield {"type": "result", "reply": " ".join(reloaded + [answer["reply"]]).strip(), "questions": questions,
           "unsupported": answer["unsupported"], "plan": new_plan, "preview": checked["preview"], "errors": checked["errors"],
           "destructive": checked["destructive"], "changes": checked["changes"],
           "ready": bool(pending) and not questions and not checked["errors"]}


@router.post("/projects/{project_id}/agent/chat")
def agent_chat(project_id: uuid.UUID, body: ChatIn, ctx: Ctx = Depends(current_ctx)):
    require(ctx, "asset.write")
    project = _project(ctx, project_id)
    state = llm.status()
    if not state["configured"]:
        raise HTTPException(503, state["message"])
    if body.messages[-1].role != "user":
        raise HTTPException(422, "the last message must be yours")
    return _stream(_chat(ctx, project, body, _clean_plan(body.plan)))


@router.post("/projects/{project_id}/agent/build")
def agent_build(project_id: uuid.UUID, body: BuildIn, ctx: Ctx = Depends(current_ctx)):
    """Builds an approved plan. Needs no AI provider: everything is recompiled and revalidated here, never taken on trust."""
    require(ctx, "asset.write")
    project = _project(ctx, project_id)
    plan = _clean_plan(body.plan)

    def events():
        yield {"type": "progress", "text": "Validating the approved design"}
        svc.verify_ids(plan, svc.existing(ctx, project_id))
        user_text = "\n".join(m.content for m in body.messages if m.role == "user")
        checked = svc.check_plan(ctx, project, plan, Catalog(ctx, project["workspace_id"]), user_text, body.folder_id)
        problems = checked["errors"] + [q["text"] for q in checked["questions"]]
        if problems:
            yield {"type": "done", "ok": False, "results": [], "plan": plan, "error": "Nothing was saved. " + " ".join(problems[:5])}
            return
        if (checked["changes"] or checked["destructive"]) and not body.confirm:
            yield {"type": "done", "ok": False, "results": [], "plan": plan, "error": "Nothing was saved. Confirm the changes to existing assets and data first."}
            return
        for event in svc.build(ctx, project, checked, body.publish, body.folder_id, plan):
            if event["type"] == "done":
                with tenant_tx(ctx) as conn:
                    audit(conn, ctx.org_id, ctx.user_id, "agent.build", "project", project_id,
                          {"ok": event["ok"], "artifacts": [{k: r[k] for k in ("kind", "name", "action")} for r in event["results"]]})
            yield event

    return _stream(events())
