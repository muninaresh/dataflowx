"""Plan steps <-> mapping spec. Only whitelisted transformations and settings are accepted; the engine's own
validation (passed in as `analyze`) is the judge of everything else."""
import copy
import json
import re

# Transformations the Builder may configure. Left out on purpose: sql_transform, stored_procedure, web_service (they run
# text or call out to other systems) and transaction_control. Such steps already in a saved mapping are kept unchanged.
ALLOWED = ("source", "target", "filter", "expression", "lookup", "joiner", "aggregator", "sorter", "deduplicate", "union",
           "rank", "router", "sequence_generator", "surrogate_key", "hash_key", "remove_null_rows", "row_existence", "window",
           "data_validation", "masking", "normalizer", "pivot", "unpivot", "flatten")
FORBIDDEN_KEYS = {"query", "override", "sql"}
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,59}$")
MAX_STEPS = 60


def _keys_in(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys_in(v)


def _links(step):
    """[(from 'node.port', to 'node.port')] for one step."""
    inputs, nid = step.get("inputs"), step["id"]
    if isinstance(inputs, dict):
        pairs = [(src, port) for port, src in inputs.items()]
    else:
        pairs = [(src, "in") for src in (inputs or [])]
    return [(src if "." in str(src) else f"{src}.out", f"{nid}.{port}") for src, port in pairs]


def layout_for(nodes, edges, keep=None):
    depth = {n["id"]: 0 for n in nodes}
    for _ in range(len(nodes)):
        for e in edges:
            a, b = e["from"].split(".")[0], e["to"].split(".")[0]
            if a in depth and b in depth:
                depth[b] = min(len(nodes), max(depth[b], depth[a] + 1))
    lanes, out = {}, {}
    for n in nodes:
        d = depth[n["id"]]
        out[n["id"]] = {"x": 80 + 240 * d, "y": 120 + 140 * lanes.get(d, 0)}
        lanes[d] = lanes.get(d, 0) + 1
    # keep the user's arrangement, unless a new step would land on top of an old one
    if keep and all(n["id"] in keep for n in nodes):
        out = {n["id"]: keep[n["id"]] for n in nodes}
    return out


def _map_by_name(cfg, incoming, columns):
    """Field mapping of a target by column name, ignoring case. Returns (fields, unmapped target columns)."""
    by_lower = {f.lower(): f for f in incoming}
    fields = [{"target": c, "source": by_lower[c.lower()]} for c in columns if c.lower() in by_lower]
    return fields, [c for c in columns if c.lower() not in by_lower]


def compile_mapping(mapping, analyze, target_columns=None, base_spec=None):
    """-> {"spec", "errors", "notes", "destructive"}.
    analyze(spec) is engine.analysis.analyze_spec bound to the project; target_columns(connection, object) -> names or None."""
    errors, notes, destructive = [], [], []
    base_nodes = {n["id"]: n for n in (base_spec or {}).get("nodes", [])}
    steps = [s for s in mapping.get("steps") or [] if isinstance(s, dict)]
    if not steps:
        return {"spec": None, "errors": ["the mapping has no steps yet"], "notes": [], "destructive": []}
    if len(steps) > MAX_STEPS:
        return {"spec": None, "errors": [f"a built mapping can have at most {MAX_STEPS} steps"], "notes": [], "destructive": []}
    nodes, edges, adds, auto = [], [], {}, []
    for step in steps:
        nid, kind = str(step.get("id") or ""), step.get("type")
        cfg = copy.deepcopy(step.get("config")) if isinstance(step.get("config"), dict) else {}
        old = base_nodes.get(nid)
        untouched = bool(old) and old.get("type") == kind and (old.get("config") or {}) == cfg
        if not _ID.match(nid):
            errors.append(f"step id {nid!r} is not valid")
            continue
        if not untouched:
            if kind not in ALLOWED:
                errors.append(f"[{nid}] the Builder does not create {kind!r} steps: add it in the Mapping Designer")
                continue
            bad = FORBIDDEN_KEYS & set(_keys_in(cfg))
            if bad:
                errors.append(f"[{nid}] the Builder does not accept {', '.join(sorted(bad))} text: use a table, a file or filter steps")
                continue
        if kind == "expression" and "add" in cfg:
            adds[nid] = cfg.pop("add") or []
            cfg["ports"] = []
        if kind == "target" and not untouched:
            cfg.setdefault("strategy", "append")
            operation = cfg.get("operation") if isinstance(cfg.get("operation"), dict) else {}
            if cfg["strategy"] == "truncate_load":
                destructive.append(f"{mapping.get('name')}: {cfg.get('object') or cfg.get('path')} is emptied and reloaded on every run")
                cfg["confirm_truncate"] = True       # only saved after the user confirms (enforced by the build request)
            if operation.get("mode") not in (None, "", "insert"):
                destructive.append(f"{mapping.get('name')}: {cfg.get('object')} rows can be changed or deleted ({operation.get('mode')})")
            if not cfg.get("fields"):
                auto.append(nid)
        try:
            edges += [{"from": a, "to": b} for a, b in _links({**step, "id": nid})]
        except (AttributeError, TypeError):
            errors.append(f"[{nid}] its inputs are not readable")
        nodes.append({"id": nid, "type": kind, "config": cfg})
    spec = {**copy.deepcopy(base_spec or {}), "spec_version": "1.0", "nodes": nodes, "edges": edges}
    if mapping.get("parameters") or "parameters" in spec:
        spec["parameters"] = mapping.get("parameters") or []

    def upstream(nid, fields):
        sources = [e["from"].split(".")[0] for e in edges if e["to"].split(".")[0] == nid]
        return (fields or {}).get(sources[0]) if sources else None

    # Expression ports and target field mappings depend on the incoming columns: fill them in flow order.
    pending = [n for n in nodes if n["id"] in adds or n["id"] in auto]
    for _ in range(len(pending)):
        fields = analyze(spec).get("fields") or {}
        ready = next((n for n in pending if upstream(n["id"], fields) is not None), None)
        if not ready:
            break
        pending.remove(ready)
        nid, incoming = ready["id"], upstream(ready["id"], fields)
        if nid in adds:
            ports = [{"name": f, "input": True, "output": True} for f in incoming]
            for a in adds[nid]:
                name = str((a or {}).get("name") or "")
                if name.lower() in {f.lower() for f in incoming}:
                    errors.append(f"[{nid}] new column {name!r} has the same name as an incoming column")
                    continue
                port = {"name": name, "output": True, "expr": str(a.get("expr") or "")}
                if a.get("type"):
                    port["type"] = a["type"]
                ports.append(port)
            ready["config"]["ports"] = ports
        else:
            cfg = ready["config"]
            columns = target_columns(cfg.get("connection"), cfg.get("object")) if target_columns and cfg.get("object") else None
            if columns:
                cfg["fields"], unmapped = _map_by_name(cfg, incoming, columns)
                if unmapped:
                    notes.append(f"Target columns left unfilled: {', '.join(unmapped)}.")
                if not cfg["fields"]:
                    errors.append(f"[{nid}] no incoming column matches a column of {cfg.get('object')}")
    spec["layout"] = layout_for(nodes, edges, (base_spec or {}).get("layout"))
    if not errors:
        errors = list(analyze(spec).get("errors") or [])
    return {"spec": spec, "errors": errors, "notes": notes, "destructive": destructive}


def spec_to_steps(spec):
    """A saved mapping as plan steps, so it can be changed by conversation. Builder-style expressions go back to "add"."""
    steps = []
    for node in spec.get("nodes", []):
        incoming = [e for e in spec.get("edges", []) if str(e.get("to", "")).split(".")[0] == node["id"]]
        named, plain = {}, []
        for e in incoming:
            src, port = str(e["from"]), (str(e["to"]).split(".") + ["in"])[1]
            src = src[:-4] if src.endswith(".out") else src
            if port == "in":
                plain.append(src)
            else:
                named[port] = src
        cfg = json.loads(json.dumps(node.get("config") or {}))
        ports = cfg.get("ports") if node.get("type") == "expression" else None
        if ports and all((p.get("input") and p.get("output") and not p.get("expr")) or
                         (p.get("output") and p.get("expr") and not p.get("input") and not p.get("variable")) for p in ports):
            cfg = {**{k: v for k, v in cfg.items() if k != "ports"},
                   "add": [{k: p[k] for k in ("name", "expr", "type") if k in p} for p in ports if p.get("expr")]}
        steps.append({"id": node["id"], "type": node.get("type"), "inputs": named or plain, "config": cfg})
    return steps
