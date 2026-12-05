"""Lineage Graph Builder, part 2 (M28): turns the walk's raw result into the structured lineage the page renders.

Adds what the walk cannot know until it is finished: resolution status of every port and node, which paths carry the selected column's
VALUE (the rest only decide which rows arrive or how they combine), left-to-right layers, the ordered step list, and the original
source columns. Pure data in, pure data out (JSON-serialisable).
"""
from . import analyzers as A
from .resolver import Builder, Index, LineageError, in_id, out_id

VALUE = A.VALUE
ORIGINS = ("source", "constant", "system", "generated")


def _combine(statuses):
    s = [x for x in statuses if x]
    if not s:
        return None
    if all(x == "resolved" for x in s):
        return "resolved"
    if all(x == "unresolved" for x in s):
        return "unresolved"
    return "partial"


def build_lineage(spec, target_node, target_column, connections=None, known_fields=None, known_types=None, known_port_fields=None):
    ix = Index(spec, connections, known_fields, known_types, known_port_fields)
    tn = ix.nodes.get(target_node)
    if tn is None:
        raise LineageError(f"the mapping has no node named {target_node!r}")
    if tn.get("type") not in A.TARGET_TYPES:
        raise LineageError(f"{target_node} is a {A.TYPE_LABELS.get(tn.get('type'), tn.get('type'))}, not a target")
    if not isinstance(target_column, str) or not target_column.strip():
        raise LineageError("choose a target column")
    b = Builder(ix)
    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 20000))
    try:
        ref = b.trace(target_node, "target", target_column)
    finally:
        sys.setrecursionlimit(old)
    return _finalize(b, ix, tn, target_column, ref)


def _finalize(b, ix, tn, tcol, tref):
    nodes = b.nodes
    pm = {(nid, p["id"]): p for nid, n in nodes.items() for p in n["ports"]}
    tport = pm[tref]
    tport["selected"] = True

    # ---- datatypes follow the value dependency upstream when a port has none of its own
    for ref in b.order:
        p = pm.get(ref)
        if p is None:
            continue
        if not p.get("datatype"):
            for role, up in p.get("_ups", []):
                if role == VALUE and pm.get(up) and pm[up].get("datatype") and p.get("kind") in ("direct", "renamed", "source", "joined", "lookup", None, "passthrough"):
                    p["datatype"] = pm[up]["datatype"]
                    break
    for e in b.edges.values():
        fp, tp = pm.get((e["from_node"], e["from_port"])), pm.get((e["to_node"], e["to_port"]))
        if fp and tp and not tp.get("datatype") and fp.get("datatype"):
            tp["datatype"] = fp["datatype"]

    # ---- resolution status, from the leaves up (b.order lists a port only after everything it depends on)
    for ref in b.order:
        p = pm.get(ref)
        if p is None:
            continue
        ups = p.get("_ups", [])
        if p.get("unresolved"):
            st = "unresolved"
        elif p.get("origin"):
            st = "resolved"
        else:
            vs = _combine([pm[u]["status"] for r, u in ups if r == VALUE and u in pm])
            cs = _combine([pm[u]["status"] for r, u in ups if r != VALUE and u in pm])
            st = vs or cs or "unresolved"
            if vs == "resolved" and cs in ("partial", "unresolved"):
                st = "partial"
        if st == "resolved" and p.get("assumed"):
            st = "partial"
        p["status"] = st
    for p in pm.values():
        p["status"] = p["status"] or ("resolved" if p.get("origin") else "unresolved")

    # ---- which ports and edges carry the value of the selected column
    into = {}
    for e in b.edges.values():
        into.setdefault((e["to_node"], e["to_port"]), []).append(e)
    seen, todo, walked = set(), [tref], set()
    while todo:
        ref = todo.pop()
        if ref in seen or ref not in pm:
            continue
        seen.add(ref)
        pm[ref]["on_value_path"] = True
        for d in pm[ref]["deps"]:
            if d["role"] != VALUE:
                continue
            for e in into.get((ref[0], d["port"]), []):
                if e["role"] == VALUE:
                    walked.add(e["id"])
                    todo.append((e["from_node"], e["from_port"]))
    for e in b.edges.values():
        e["context"] = e["id"] not in walked
    for n in nodes.values():
        n["context_only"] = not any(p["on_value_path"] for p in n["ports"])
        sts = [p["status"] for p in n["ports"] if p["dir"] == "out"]
        n["status"] = _combine(sts) or "resolved"

    # ---- layers (left to right): a node sits one step right of the furthest node that feeds it
    feeders = {nid: set() for nid in nodes}
    for e in b.edges.values():
        if e["from_node"] != e["to_node"]:
            feeders[e["to_node"]].add(e["from_node"])
    layer, remaining = {}, set(nodes)
    while remaining:
        ready = [x for x in remaining if all(f in layer for f in feeders[x] if f in nodes)]
        if not ready:                                   # cannot happen for a walk result; guard anyway
            ready = [min(remaining)]
        for x in ready:
            layer[x] = 1 + max([layer[f] for f in feeders[x] if f in layer], default=-1)
            remaining.discard(x)
    for nid, n in nodes.items():
        n["layer"] = layer[nid]
    nodes[tref[0]]["layer"] = max(n["layer"] for n in nodes.values() if n["id"] != tref[0]) + 1 if len(nodes) > 1 else 0

    # ---- steps: one row per traced output port, upstream first
    steps, no = [], 0
    names = {nid: n["name"] for nid, n in nodes.items()}
    for n in sorted(nodes.values(), key=lambda x: (x["layer"], x["context_only"], x["name"])):
        for p in n["ports"]:
            if p["dir"] != "out" or p["name"] == "?":
                continue
            no += 1
            ins = []
            for d in p["deps"]:
                ip = next((q for q in n["ports"] if q["id"] == d["port"]), None)
                if ip:
                    ins.append({"port": ip["id"], "name": ip["name"], "role": d["role"]})
            ups = [{"node": u[0], "node_name": names.get(u[0]), "port": u[1], "name": pm[u]["name"] if u in pm else None, "role": r} for r, u in p.get("_ups", []) if u in pm]
            cond = None
            if p["kind"] in ("direct", "renamed") and n["type"] in ("filter", "router", "joiner", "lookup", "remove_null_rows", "deduplicate", "row_existence", "data_validation"):
                cond = (n["props"].get("condition") or (p.get("props") or {}).get("group_condition") or "; ".join((p.get("props") or {}).get("conditions") or []) or None)
            steps.append({"step": no, "node": n["id"], "node_name": n["name"], "type": n["type"], "type_label": n["type_label"], "node_kind": n["kind"], "port": p["id"],
                          "output": p["name"], "outport": p.get("outport"), "kind": p["kind"], "expression": p.get("expression"), "condition": cond, "inputs": ins, "upstream": ups,
                          "datatype": p.get("datatype"), "status": p["status"], "context": not p["on_value_path"], "origin": p.get("origin"),
                          "info": _info(n, p), "designer_node": n.get("designer_node"), "assumed": p.get("assumed"), "unresolved": p.get("unresolved")})

    # ---- original source columns
    sources, seen_src = [], set()
    for nid, n in nodes.items():
        for p in n["ports"]:
            ph = p.get("physical")
            if p["dir"] != "out" or not ph or (ph.get("mode") == "query" and n["kind"] != "table"):
                continue
            key = (ph.get("connection"), ph.get("object") or ph.get("path"), ph.get("column"))
            if key in seen_src:
                continue
            seen_src.add(key)
            sources.append({"node": nid, "instance": n["name"] if n["kind"] != "table" else None, "connection": ph.get("connection"), "connection_type": ph.get("connection_type"),
                            "table": ph.get("object"), "path": ph.get("path"), "column": ph["column"], "datatype": p.get("datatype"), "via_sql": n["kind"] == "table",
                            "context": not p["on_value_path"], "port": p["id"], "status": p["status"]})
    sources.sort(key=lambda s: (s["context"], str(s["table"] or s["path"]), s["column"]))

    # ---- problems, in plain words
    problems = []
    for nid, n in nodes.items():
        for p in n["ports"]:
            if p.get("unresolved") and p["name"] != "?" or (p["name"] == "?" and p.get("unresolved")):
                problems.append({"node": nid, "node_name": n["name"], "port": p["id"], "message": p["unresolved"], "context": not p["on_value_path"], "level": "unresolved"})
            elif p.get("assumed"):
                problems.append({"node": nid, "node_name": n["name"], "port": p["id"], "message": p["assumed"], "context": not p["on_value_path"], "level": "assumed"})
    for n in nodes.values():
        for msg in (n["props"].get("unresolved") or []) if n["kind"] == "sql" else []:
            if not any(x["message"] == msg for x in problems):
                problems.append({"node": n["id"], "node_name": n["name"], "port": None, "message": msg, "context": n["context_only"], "level": "unresolved"})
    value_leaves = [p for n in nodes.values() for p in n["ports"] if p["on_value_path"] and p["dir"] == "out" and (p.get("origin") in ORIGINS or p.get("unresolved"))]
    status = tport["status"]
    cfg = tn.get("config") or {}
    out_nodes = []
    for n in nodes.values():
        for p in n["ports"]:
            p.pop("_ups", None)
        out_nodes.append(n)
    edges = list(b.edges.values())
    return {
        "version": "M28", "status": status,
        "target": {"node": tn["id"], "type": tn.get("type"), "type_label": A.TYPE_LABELS.get(tn.get("type"), tn.get("type")), "column": tcol, "port": tref[1],
                   "datatype": tport.get("datatype"), "connection": ix.connection(cfg.get("connection")), "object": cfg.get("object"), "path": cfg.get("path"),
                   "loading": nodes[tref[0]]["props"], "origin": tport.get("origin"), "kind": tport.get("kind")},
        "nodes": sorted(out_nodes, key=lambda n: (n["layer"], n["name"])), "edges": edges, "steps": steps, "source_columns": sources, "problems": problems,
        "assumptions": list(dict.fromkeys(b.assumptions)), "warnings": list(dict.fromkeys(b.warnings)),
        "stats": {"nodes": len(nodes), "edges": len(edges), "layers": 1 + max(n["layer"] for n in nodes.values()), "steps": len(steps),
                  "value_nodes": sum(1 for n in nodes.values() if not n["context_only"]), "sources": sum(1 for s in sources if not s["context"]),
                  "resolved_leaves": sum(1 for p in value_leaves if not p.get("unresolved")), "unresolved_leaves": sum(1 for p in value_leaves if p.get("unresolved"))},
    }


def _info(n, p):
    """The 'source or target information' column of the detailed view."""
    pr = n["props"]
    conn = (pr.get("connection") or {}) if isinstance(pr.get("connection"), dict) else {"name": pr.get("connection")}
    c = conn.get("name")
    if n["kind"] == "source":
        ph = p.get("physical") or {}
        what = ph.get("object") or ph.get("path") or ("SQL override" if ph.get("mode") == "query" else None)
        return f"Source {c + ': ' if c else ''}{what}.{ph.get('column')}" if what else "Source"
    if n["kind"] == "table":
        return f"Table {c + ': ' if c else ''}{pr.get('table')}"
    if n["kind"] == "sql":
        return "SQL query"
    if n["kind"] == "lookup_source":
        return f"Lookup source {pr.get('object') or pr.get('path') or 'SQL override'}"
    if n["kind"] == "target":
        return f"Target {c + ': ' if c else ''}{pr.get('object') or pr.get('path') or ''}".strip()
    return None


# ---------------------------------------------------------------------------------------------------------------- targets
def list_targets(spec, connections=None, known_fields=None, known_types=None, known_port_fields=None):
    """The target instances of a mapping and their columns: [{node, type, connection, object, path, columns:[{name, source, datatype}], columns_known}]."""
    ix = Index(spec, connections, known_fields, known_types, known_port_fields)
    out = []
    for nid, n in ix.nodes.items():
        if n.get("type") not in A.TARGET_TYPES:
            continue
        cfg = n.get("config") or {}
        mapping = cfg.get("fields")
        cols, known = [], True
        if isinstance(mapping, list) and mapping:
            for m in mapping:
                if isinstance(m, dict) and m.get("target"):
                    src = m.get("source")
                    ups = ix.links(nid, "in")
                    dt = None
                    if src and ups:
                        dt = (ix.known_types.get(ups[0][0]) or {}).get(src)
                    cols.append({"name": m["target"], "source": src or None, "datatype": dt})
        else:
            names = ix.fields(nid, "in")
            if names is None:
                known = False
            else:
                ups = ix.links(nid, "in")
                cols = [{"name": x, "source": x, "datatype": (ix.known_types.get(ups[0][0]) or {}).get(x) if ups else None} for x in names]
        out.append({"node": nid, "type": n.get("type"), "type_label": A.TYPE_LABELS.get(n.get("type")), "connection": ix.connection(cfg.get("connection")),
                    "object": cfg.get("object"), "path": cfg.get("path"), "connected": bool(ix.links(nid, "in")), "columns": cols, "columns_known": known})
    out.sort(key=lambda t: t["node"].lower())
    return out
