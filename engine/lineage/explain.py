"""Lineage Explanation Generator (M28): plain-language sentences written from the structured lineage (never from templates of a
particular mapping). Every sentence names the node and port it is about, so the page can jump to it."""
from . import analyzers as A

VALUE = A.VALUE


def _q(s):
    return f"`{s}`"


def _join(items, word="and"):
    items = [str(i) for i in items]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {word} " + items[-1]


def explain(lin):
    nodes = {n["id"]: n for n in lin["nodes"]}
    ports = {(n["id"], p["id"]): p for n in lin["nodes"] for p in n["ports"]}
    into = {}
    for e in lin["edges"]:
        into.setdefault((e["to_node"], e["to_port"]), []).append(e)

    def ups(ref, roles=(VALUE,)):
        """(node, port) references feeding an output port, with the role of each dependency."""
        out = []
        for d in ports[ref]["deps"]:
            if d["role"] not in roles:
                continue
            for e in into.get((ref[0], d["port"]), []):
                if e["role"] == d["role"]:
                    out.append(((e["from_node"], e["from_port"]), d["role"], ports[(ref[0], d["port"])]["name"]))
        return out

    def label(ref):
        n, p = nodes[ref[0]], ports[ref]
        if n["kind"] in ("parameter", "system"):
            return n["name"]
        return f"the {n['type_label']} {n['name']} ({p['name']})" if n["kind"] in ("transformation",) else f"{n['name']}.{p['name']}"

    t = lin["target"]
    tref = (t["node"], t["port"])
    lines, seen, queue = [], set(), [tref]
    tname = f"{t['node']}.{t['column']}"
    while queue:
        ref = queue.pop(0)
        if ref in seen or ref not in ports:
            continue
        seen.add(ref)
        n, p = nodes[ref[0]], ports[ref]
        value_ups = ups(ref)
        ctx_ups = ups(ref, tuple(r for r in {d["role"] for d in p["deps"]} if r != VALUE))
        for u, _, _ in value_ups:
            queue.append(u)
        text = _sentence(n, p, value_ups, ctx_ups, label, nodes, ports, tname, ref == tref, into)
        if text:
            lines.append({"text": text, "node": n["id"], "port": p["id"], "level": "value"})
    # what only decides row eligibility, joins and so on
    src = [s for s in lin["source_columns"] if not s["context"]]
    names = [f"{s['table'] or s['path'] or s['instance']}.{s['column']}" for s in src]
    if names:
        lines.append({"text": f"Original source column{'s' if len(names) != 1 else ''}: {_join(names)}.", "node": None, "port": None, "level": "summary"})
    else:
        lines.append({"text": "No original source column supplies this value (it is a constant, a parameter, or created by a transformation)." if lin["status"] != "unresolved"
                      else "No original source column could be reached: see the unresolved items.", "node": None, "port": None, "level": "summary"})
    ctx = [s for s in lin["source_columns"] if s["context"]]
    if ctx:
        shown = [f"{s['table'] or s['path'] or s['instance']}.{s['column']}" for s in ctx][:12]
        lines.append({"text": "Other columns only decide which rows reach the target or how they are combined (filters, joins, grouping, lookups): "
                              + _join(shown) + (" …" if len(ctx) > 12 else "") + ".", "node": None, "port": None, "level": "summary"})
    return lines


def _sentence(n, p, value_ups, ctx_ups, label, nodes, ports, tname, is_target, into):
    name, col, kind, expr = n["name"], p["name"], p.get("kind"), p.get("expression")
    src_text = _join([label(u) for u, _, _ in value_ups]) if value_ups else None
    pr = p.get("props") or {}
    if is_target:
        base = f"The target column {tname} receives data from {src_text}." if src_text else f"The target column {tname} is not loaded from any upstream column."
        return base + (f" It is loaded as {_q(expr)}." if expr and kind == "renamed" else "")
    if p.get("unresolved"):
        return f"{name}.{col} could not be resolved: {p['unresolved']}"
    k = n["kind"]
    if k == "parameter":
        return f"The value comes from the mapping parameter {name} (default {n['props'].get('default')!r})."
    if k == "system":
        return f"The value comes from the system variable {name}, set by the engine for every run."
    if k == "table":
        return f"{col} is the physical column {n['props'].get('table')}.{col}" + (f" of connection {n['props']['connection']['name']}" if (n['props'].get('connection') or {}).get('name') else "") + "."
    if k == "sql":
        s = f"The SQL override of {n['props'].get('owner')} computes {col}"
        s += f" as {_q(p.get('expression'))}" if p.get("expression") and p.get("kind") not in ("direct", "renamed") else (f" from {_q(p.get('expression'))}" if p.get("expression") else "")
        if src_text:
            s += f", reading {src_text}"
        chain = [c for c in (n["props"].get("column_chain") or [])[1:]]
        if chain:
            s += "; through the nested query it is " + _join([_q(c["expression"]) for c in chain])
        cl = [c for c in (n["props"].get("clauses") or []) if c.get("clause") in ("join", "where", "group_by", "having")]
        if cl:
            s += ". Query conditions: " + "; ".join(f"{c['clause'].replace('_', ' ').upper()} {c['text']}" for c in cl[:4])
        return s + "."
    if k in ("source", "lookup_source"):
        ph = p.get("physical") or {}
        where = ph.get("object") or ph.get("path")
        if ph.get("mode") == "query" or (value_ups and not where):
            return f"{col} is delivered by the source {n['name']} from its override SQL query."
        return f"{col} originates from the source {n['name']}" + (f" ({ph.get('connection')}: {where})" if where else "") + "."
    # transformations
    lab = f"{n['type_label']} {name}"
    t = n["type"]
    if p.get("origin") == "constant":
        return f"{lab} sets {col} to the constant {_q(expr)}." if expr else f"{lab} sets {col} to a constant."
    if t == "expression":
        chain = pr.get("chain") or []
        s = f"{lab} calculates {col} as {_q(expr)}" if kind != "direct" and expr else f"{lab} passes {col} through unchanged"
        if kind in ("calculated", "conditional", "derived", "renamed") and src_text:
            s += f", using {_join([ports[u]['name'] for u, _, _ in value_ups])}"
        if chain:
            s += "; it relies on " + _join([f"{c['port']} = {_q(c['expression'])}" for c in chain])
        return s + "."
    if t == "aggregator":
        if kind == "aggregated":
            gb = pr.get("group_by") or []
            return f"{lab} calculates {_q(expr)} as {col}" + (f", grouped by {_join(gb)}" if gb else " over all rows") + "."
        return f"{lab} passes the group-by column {col} through; it produces one row per distinct value."
    if t == "joiner":
        side = pr.get("side")
        cond = _join(pr.get("conditions") or [])
        return f"{lab} takes {col} from its {side} input" + (f" in a {pr.get('join_type')} join on {_q(cond)}" if cond else "") + "."
    if t == "lookup":
        if kind == "lookup":
            cond = _join(pr.get("conditions") or [])
            return f"{lab} returns the lookup column {pr.get('lookup_column')} as {col}" + (f", matching on {_q(cond)}" if cond else "") + (f"; when nothing matches it uses {pr['default']!r}" if pr.get("default") not in (None, "") else "") + "."
        return f"{lab} passes {col} through unchanged."
    if t == "filter":
        return f"{lab} passes {col} through unchanged; only rows where {_q(pr.get('condition'))} is true continue (this affects which rows arrive, not the value)."
    if t == "masking":
        if kind == "direct":
            return f"{lab} passes {col} through unchanged (no masking rule for it)."
        return f"{lab} writes {col} as an irreversibly masked value ({str(pr.get('technique', '')).replace('_', ' ')} masking)" + (f", reading {src_text}" if src_text and kind == "derived" else "") + "."
    if t == "stored_procedure":
        if kind == "derived":
            return f"{lab} writes {col} from what {pr.get('routine') or 'the stored procedure'} returns ({str(pr.get('direction', '')).lower() or 'out'}), computed by the database from " + (src_text or "the values it was given") + "."
        return f"{lab} passes {col} through unchanged and adds the procedure's output columns next to it."
    if t == "sequence_generator":
        if kind == "generated":
            what = "the current value of the sequence (the number this record received as NEXTVAL)" if pr.get("port") == "CURRVAL" else "the next sequence number"
            return f"{lab} generates {col} as {what}, starting at {pr.get('start_value', 1)} and adding {pr.get('increment_by', 1)} per record."
        return f"{lab} passes {col} through unchanged and adds the sequence columns next to it."
    if t == "normalizer":
        if kind == "derived":
            return f"{lab} writes {col} from the repeating columns {src_text or ', '.join(pr.get('normalized_columns') or [])}: one output row per value that is kept."
        if kind == "generated":
            return f"{lab} generates {col} (group identifier, source column name or occurrence number of the repeating value)."
        return f"{lab} passes {col} through unchanged and repeats it on every output row of the record."
    if t == "transaction_control":
        return f"{lab} passes {col} through unchanged; {_q(pr.get('expression'))} only decides where the target commits or rolls back its transaction."
    if t == "router":
        return f"{lab} passes {col} through to group {pr.get('group')}" + (f" (rows where {_q(pr['group_condition'])})" if pr.get("group_condition") else "") + "; the conditions decide routing, not the value."
    if t == "union":
        return f"{lab} combines {col} from {pr.get('inputs') or len(value_ups)} inputs: {src_text}."
    if t in ("window", "rank"):
        return f"{lab} calculates {_q(expr)} as {col}." if kind == "window" else f"{lab} passes {col} through unchanged."
    if kind in ("direct",) and not expr:
        return f"{lab} passes {col} through unchanged" + (f" ({p['description']})" if p.get("description") and "unchanged" not in p["description"] else "") + "."
    if expr:
        return f"{lab} produces {col} as {_q(expr)}" + (f", reading {src_text}" if src_text else "") + "."
    return f"{lab}: {p.get('description') or col}."
