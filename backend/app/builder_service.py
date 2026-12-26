"""M45: the Builder's plan -> check -> build logic. Artifacts are created and changed ONLY through the existing route
functions, so permissions, tenant isolation, audit, revisions and save rules are the ones the designers use."""
import json
import re

from fastapi import HTTPException

from engine.analysis import analyze_spec
from engine.builder import compiler
from engine.builder.workflow import compile_workflow
from engine.workflow import validate as validate_workflow_spec

from . import routes_mappings as rm, routes_sessions as rs, routes_workflows as rw
from .builder_context import DATA_ROOT
from .deps import Ctx, tenant_tx
from .routes_connections import make_resolver

KINDS = ("mappings", "sessions", "workflows")
TABLE = {"mappings": "mappings", "sessions": "mapping_tasks", "workflows": "workflows"}
NAME_RE = re.compile(r"^[^\x00-\x1f]{1,100}$")


def empty_plan():
    return {k: [] for k in KINDS}


def existing(ctx: Ctx, project_id):
    """{kind: [{id, name, folder_id, ...}]} of what is saved in the project."""
    return {"mappings": rm.list_mappings(project_id, ctx), "sessions": rs.list_sessions(project_id, ctx),
            "workflows": rw.list_workflows(project_id, ctx)}


def _same(a, b):
    return str(a).strip().lower() == str(b).strip().lower()


def verify_ids(plan, saved):
    """Ids in a plan come from the browser: keep only those of artifacts that exist in THIS project."""
    for kind in KINDS:
        known = {str(x["id"]) for x in saved[kind]}
        for art in plan.get(kind, []):
            if art.get("id") and str(art["id"]) not in known:
                art.pop("id", None)
                art.pop("revision", None)
    return plan


def carry_identity(new, previous, loaded):
    """The model never chooses ids: an artifact keeps the id of the one with the same key (or a saved one it loaded)."""
    for kind in KINDS:
        before = {a.get("key"): a for a in previous.get(kind, []) if a.get("key")}
        for art in new.get(kind, []):
            art.pop("id", None)
            art.pop("revision", None)
            old = before.get(art.get("key"))
            seen = loaded.get((kind, str(art.get("name", "")).strip().lower()))
            source = old if old and old.get("id") else seen
            if source:
                art["id"] = source["id"]
                if source.get("revision"):
                    art["revision"] = source["revision"]
    return new


def load_definition(ctx, kind, row):
    if kind == "mappings":
        data = rm.get_mapping(row["id"], None, ctx)
        return {"key": f"saved_{str(row['id'])[:8]}", "id": str(row["id"]), "revision": data["revision"], "name": data["name"],
                "description": data["description"], "parameters": data["spec"].get("parameters", []),
                "steps": compiler.spec_to_steps(data["spec"])}
    data = rw.get_workflow(row["id"], ctx)
    spec = data["spec"]
    sessions = {str(s["id"]): s["name"] for s in rs.list_sessions(data["project_id"], ctx)}
    nodes = []
    for n in spec.get("nodes", []):
        cfg = dict(n.get("config") or {})
        if n.get("type") == "run_session" and cfg.get("session_id") in sessions:
            cfg["session"] = sessions[cfg.pop("session_id")]
        nodes.append({**n, "config": cfg})
    return {"key": f"saved_{str(row['id'])[:8]}", "id": str(row["id"]), "revision": data["revision"], "name": data["name"],
            "description": data.get("description"), "parameters": spec.get("parameters", []), "variables": spec.get("variables", []),
            "nodes": nodes, "edges": spec.get("edges", [])}


def refresh_changed(ctx, plan):
    """An artifact edited in a designer since the Builder last saw it is reloaded, so those edits are never overwritten."""
    notes = []
    for kind, getter in (("mappings", lambda i: rm.get_mapping(i, None, ctx)), ("workflows", lambda i: rw.get_workflow(i, ctx))):
        for i, art in enumerate(plan.get(kind, [])):
            if art.get("id") and art.get("revision") and getter(art["id"])["revision"] != art["revision"]:
                fresh = load_definition(ctx, kind, {"id": art["id"]})
                fresh["key"] = art.get("key")
                plan[kind][i] = fresh
                notes.append(f"{fresh['name']} was changed in the designer, so its latest saved version was reloaded.")
    return notes


def connection_questions(plan, types, user_text, saved_specs):
    """Never guess between connections: several of one kind and the user named none of them -> ask."""
    used, text = {}, user_text.lower()
    for m in plan.get("mappings", []):
        old = saved_specs.get(str(m.get("id")), {})
        kept = {(n.get("config") or {}).get("connection") for n in old.get("nodes", [])}
        for step in m.get("steps") or []:
            cfg = step.get("config") or {}
            src = cfg.get("source") if step.get("type") == "lookup" else cfg
            name = src.get("connection") if isinstance(src, dict) else None
            if name and name not in kept:
                used.setdefault(name, f"{step.get('type')} step of {m.get('name')}")
    questions, errors, asked = [], [], set()
    for name, where in used.items():
        kind = types.get(name)
        if not kind:
            errors.append(f"Connection {name!r} does not exist. An administrator must create it under Connections.")
            continue
        others = sorted(n for n, t in types.items() if t == kind)
        named = [n for n in others if re.search(rf"(?<![\w-]){re.escape(n.lower())}(?![\w-])", text)]
        if len(others) > 1 and name not in named and kind not in asked:
            asked.add(kind)
            label = {"postgres": "PostgreSQL", "mysql": "MySQL", "file": "file"}.get(kind, kind)
            questions.append({"text": f"There are several {label} connections. Which one should the {where} use?", "options": others[:6]})
    return questions, errors


def _next_label(ctx, mapping_id):
    labels = {v["label"] for v in rm.get_mapping(mapping_id, None, ctx)["versions"]}
    n = 1
    while f"v{n}" in labels:
        n += 1
    return f"v{n}"


def check_plan(ctx: Ctx, project, plan, catalog, user_text, folder_id=None):
    """Compiles and validates everything. -> {"preview", "errors", "questions", "destructive", "changes", "compiled"}."""
    saved = existing(ctx, project["id"])
    by_id = {k: {str(x["id"]): x for x in saved[k]} for k in KINDS}
    errors, preview, destructive, changes, compiled = [], [], [], [], {k: [] for k in KINDS}
    saved_specs = {}
    resolver = make_resolver(ctx, project["workspace_id"])
    analyze = lambda spec: analyze_spec(spec, DATA_ROOT, resolver)
    columns = lambda c, o: catalog.column_names(c, o) if c in catalog.rows else None

    for kind in KINDS:
        seen = set()
        for art in plan.get(kind, []):
            name = str(art.get("name") or "").strip()
            label = f"{kind[:-1].title()} {name or '(unnamed)'}"
            if not NAME_RE.match(name):
                errors.append(f"{label}: give it a name of 1 to 100 characters.")
                continue
            if name.lower() in seen:
                errors.append(f"{label}: the name is used twice in this plan.")
            seen.add(name.lower())
            old = by_id[kind].get(str(art.get("id")))
            clash = [x for x in saved[kind] if _same(x["name"], name) and str(x["id"]) != str(art.get("id"))
                     and str(x.get("folder_id") or "") == str((old.get("folder_id") if old else folder_id) or "")]
            if clash:
                errors.append(f"{label}: a {kind[:-1]} with this name already exists. Ask to change the existing one, or choose another name.")
            if old and kind != "sessions" and not _same(old["name"], name):
                errors.append(f"{label}: renaming a saved {kind[:-1]} is not supported (it is saved as {old['name']!r}).")

    for m in plan.get("mappings", []):
        base = None
        if m.get("id"):
            base = rm.get_mapping(m["id"], None, ctx)["spec"]
            saved_specs[str(m["id"])] = base
        result = compiler.compile_mapping(m, analyze, columns, base)
        spec = result["spec"]
        same = bool(base and spec) and all(base.get(k) == spec.get(k) for k in ("nodes", "edges", "parameters"))
        action = "unchanged" if same else "update" if base else "create"
        errors += [f"{m.get('name')}: {e}" for e in result["errors"]]
        if action != "unchanged":
            destructive += result["destructive"]
        if action == "update":
            changes.append(f"mapping {m.get('name')} (a new revision is saved)")
        compiled["mappings"].append({"art": m, "spec": spec, "action": action})
        nodes = (spec or {}).get("nodes", [])
        preview.append({"kind": "mapping", "name": m.get("name"), "action": action, "notes": result["notes"],
                        "steps": [{"id": n["id"], "type": n["type"], "detail": _detail(n),
                                   "from": [e["from"].removesuffix(".out") for e in spec["edges"] if e["to"].split(".")[0] == n["id"]],
                                   "config": n["config"]} for n in _flow(spec, nodes)]})

    mapping_names = {}
    for x in saved["mappings"]:
        mapping_names.setdefault(x["name"].lower(), []).append(str(x["id"]))
    for c in compiled["mappings"]:
        name = str(c["art"].get("name", "")).lower()
        mapping_names[name] = [str(c["art"].get("id") or f"draft:{name}")]
    for s in plan.get("sessions", []):
        found = mapping_names.get(str(s.get("mapping", "")).lower(), [])
        if len(found) != 1:
            errors.append(f"Session {s.get('name')}: " + (f"mapping {s.get('mapping')!r} does not exist." if not found else
                                                          f"several mappings are called {s.get('mapping')!r}; rename one first."))
        old = by_id["sessions"].get(str(s.get("id")))
        if old and found and str(old["mapping_id"]) != found[0]:
            errors.append(f"Session {s.get('name')}: a session cannot be moved to another mapping. Create a new session instead.")
        try:
            body = rs.SessionUpdate(name=str(s.get("name") or "").strip(), description=s.get("description"), version=s.get("version"),
                                    params=s.get("params") or {}, error_policy=s.get("error_policy"), max_errors=s.get("max_errors"))
            rs._check_params(body.params)
        except HTTPException as exc:
            errors.append(f"Session {s.get('name')}: {exc.detail}")
            continue
        except ValueError:
            errors.append(f"Session {s.get('name')}: a setting has a value that is not allowed (error policy is reject or fail).")
            continue
        action = "create"
        if old:
            now = rs.get_session(old["id"], ctx)
            action = "unchanged" if (body.name, body.description, body.version, body.params, body.error_policy, body.max_errors) == (
                now["name"], now["description"], now["version_label"], now["params"], now["error_policy"], now["max_errors"]) else "update"
        if action == "update":
            changes.append(f"session {s.get('name')} (its settings are replaced)")
        compiled["sessions"].append({"art": s, "body": body, "action": action})
        preview.append({"kind": "session", "name": s.get("name"), "action": action, "mapping": s.get("mapping"),
                        "settings": {k: v for k, v in (("error policy", body.error_policy), ("max errors", body.max_errors),
                                                       ("parameters", body.params), ("version", body.version)) if v not in (None, {})}, "notes": []})

    session_ids = {x["name"].lower(): str(x["id"]) for x in saved["sessions"]}
    session_ids.update({str(s.get("name", "")).lower(): str(s.get("id") or f"draft:{s.get('name')}") for s in plan.get("sessions", [])})
    session_names = {v: k for k, v in session_ids.items()}
    published = {str(x["id"]) for x in saved["workflows"] if x.get("published_version")}
    for w in plan.get("workflows", []):
        try:
            spec, problems = compile_workflow(w, lambda n: session_ids.get(str(n).lower()))
            check = validate_workflow_spec(spec, sessions=set(session_ids.values()), connections=set(catalog.rows), workflows=published)
            problems += [e["message"] for e in check["errors"]]
        except (TypeError, ValueError, KeyError, AttributeError):
            spec, problems = None, ["the workflow definition is not readable"]
        errors += [f"{w.get('name')}: {p}" for p in problems]
        action = "create"
        if w.get("id") and spec:
            base = rw.get_workflow(w["id"], ctx)["spec"]
            spec = {**base, **{k: spec[k] for k in ("nodes", "edges", "parameters", "variables")}}
            ids = {n["id"] for n in spec["nodes"]}
            if not ids <= set(base.get("layout") or {}):
                spec["layout"] = compile_workflow(w, lambda n: session_ids.get(str(n).lower()))[0]["layout"]
            action = "unchanged" if all(base.get(k) == spec.get(k) for k in ("nodes", "edges", "parameters")) else "update"
        if action == "update":
            changes.append(f"workflow {w.get('name')} (a new revision is saved)")
        compiled["workflows"].append({"art": w, "spec": spec, "action": action})
        preview.append({"kind": "workflow", "name": w.get("name"), "action": action, "notes": [], "steps": [
            {"id": n["id"], "type": n["type"], "detail": session_names.get((n.get("config") or {}).get("session_id"), n.get("name") or ""),
             "from": [e["from"] for e in (spec or {}).get("edges", []) if e["to"] == n["id"]]} for n in (spec or {}).get("nodes", [])]})

    questions, more = connection_questions(plan, catalog.types, user_text, saved_specs)
    return {"preview": preview, "errors": errors + more, "questions": questions, "destructive": destructive,
            "changes": changes, "compiled": compiled}


def _flow(spec, nodes):
    pos = (spec or {}).get("layout") or {}
    return sorted(nodes, key=lambda n: (pos.get(n["id"], {}).get("x", 0), pos.get(n["id"], {}).get("y", 0)))


def _detail(node):
    c = node.get("config") or {}
    if node["type"] in ("source", "target"):
        extra = f", {c.get('strategy')}" if node["type"] == "target" else ""
        return f"{c.get('connection')}: {c.get('object') or c.get('path')}{extra}"
    if node["type"] == "filter":
        return str(c.get("condition") or "")
    if node["type"] == "expression":
        return ", ".join(f"{p['name']} = {p.get('expr')}" for p in c.get("ports", []) if p.get("expr"))
    if node["type"] == "lookup":
        src = c.get("source") or {}
        return f"{src.get('object') or src.get('path')} on " + ", ".join(f"{x.get('input')} = {x.get('lookup')}" for x in c.get("conditions") or [])
    return json.dumps(c, default=str)[:160]


def build(ctx: Ctx, project, checked, publish, folder_id, plan):
    """Creates / updates what check_plan approved, in dependency order. Yields progress events; the last one is "done".
    Stops at the first failure and reports exactly what was saved; ids are written into the plan so a retry continues."""
    results, compiled = [], checked["compiled"]
    mapping_ids = {x["name"].lower(): str(x["id"]) for x in rm.list_mappings(project["id"], ctx)}
    session_ids = {x["name"].lower(): str(x["id"]) for x in rs.list_sessions(project["id"], ctx)}

    def done(kind, art, ident, action, valid=True, problems=()):
        results.append({"kind": kind, "name": art["name"], "id": str(ident), "action": action, "valid": valid, "errors": list(problems)})

    step = "starting"
    try:
        for c in compiled["mappings"]:
            art, spec, action = c["art"], c["spec"], c["action"]
            step = f"mapping {art['name']}"
            yield {"type": "progress", "text": f"Saving {step}"}
            if action == "create":
                made = rm.create_mapping(project["id"], rm.MappingIn(folder_id=folder_id, name=art["name"].strip(),
                                         description=(art.get("description") or "")[:500] or None, spec=spec), ctx)
                art["id"], art["revision"] = str(made["id"]), 1
            elif action == "update":
                art["revision"] = rm.save_spec(art["id"], rm.SpecIn(spec=spec, note="AI Builder", base_revision=art.get("revision")), ctx)["revision"]
            mapping_ids[art["name"].strip().lower()] = art["id"]
            yield {"type": "progress", "text": f"Validating {step}"}
            check = rm.validate_mapping(art["id"], None, ctx)
            done("mapping", art, art["id"], action, check["valid"], check["errors"])
            if publish and check["valid"]:
                versions = rm.get_mapping(art["id"], None, ctx)["versions"]
                if not versions or versions[0]["revision"] != check["revision"]:
                    step = f"publishing {art['name']}"
                    yield {"type": "progress", "text": f"Publishing {art['name']}"}
                    rm.publish_mapping(art["id"], rm.PublishIn(label=_next_label(ctx, art["id"])), ctx)
        for c in compiled["sessions"]:
            art, body, action = c["art"], c["body"], c["action"]
            step = f"session {body.name}"
            yield {"type": "progress", "text": f"Saving {step}"}
            mapping_id = mapping_ids[str(art.get("mapping", "")).strip().lower()]
            if publish and not rm.get_mapping(mapping_id, None, ctx)["versions"]:
                rm.publish_mapping(mapping_id, rm.PublishIn(label="v1"), ctx)
            if action == "create":
                made = rs.create_session(project["id"], rs.SessionIn(folder_id=folder_id, mapping_id=mapping_id, **body.model_dump()), ctx)
                art["id"] = str(made["id"])
            elif action == "update":
                rs.update_session(art["id"], body, ctx)
            session_ids[body.name.lower()] = art["id"]
            done("session", art, art["id"], action)
        for c in compiled["workflows"]:
            art, action = c["art"], c["action"]
            step = f"workflow {art['name']}"
            yield {"type": "progress", "text": f"Saving {step}"}
            spec, problems = compile_workflow(art, lambda n: session_ids.get(str(n).strip().lower()))
            if problems:
                raise HTTPException(422, "; ".join(problems))
            if action == "create":
                made = rw.create_workflow(project["id"], rw.WorkflowIn(folder_id=folder_id, name=art["name"].strip(),
                                          description=(art.get("description") or "")[:500] or None, spec=spec), ctx)
                art["id"], art["revision"] = str(made["id"]), 1
            elif action == "update":
                new = c["spec"]
                for n in new["nodes"]:          # sessions created a moment ago now have real ids
                    ref = (n.get("config") or {}).get("session_id", "")
                    if ref.startswith("draft:"):
                        n["config"]["session_id"] = session_ids[ref[6:].lower()]
                art["revision"] = rw.save_workflow(art["id"], rw.WorkflowSpecIn(spec=new, note="AI Builder", base_revision=art.get("revision")), ctx)["revision"]
            saved = rw.get_workflow(art["id"], ctx)
            check = rw.validate_workflow(art["id"], rw.WorkflowValidateIn(spec=saved["spec"]), ctx)
            done("workflow", art, art["id"], action, not check["errors"], [e["message"] for e in check["errors"]])
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = "; ".join([detail.get("message", "")] + list(detail.get("errors") or []))
        yield {"type": "done", "ok": False, "results": results, "plan": plan, "error": f"Stopped at {step}: {detail}"}
        return
    yield {"type": "done", "ok": all(r["valid"] for r in results), "results": results, "plan": plan, "error": None}
