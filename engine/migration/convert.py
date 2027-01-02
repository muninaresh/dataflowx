"""IR -> DataFlowX spec. A mapping is emitted only when ALL of its logic converts; nothing is dropped silently."""
import re

from .. import expression as ex
from .mapplets import expand
from .powercenter import missing_dependencies

_TOKEN = re.compile(r"'(?:[^']|'')*'|\$\$?[A-Za-z_]\w*|[A-Za-z_]\w*|\s+|.", re.S)
_WORDS = {"AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE"}

class Unsupported(Exception):
    pass

def _sorter(name, t):
    if t["props"].get("Distinct") == "YES" or t["props"].get("Case Sensitive") == "NO":
        raise Unsupported(f"{name}: distinct or case-insensitive sort")
    nulls_low = t["props"].get("Null Treated Low") == "YES"
    keys = [{"field": p["name"], "order": "desc" if p.get("desc") else "asc",
             "nulls": "last" if nulls_low == bool(p.get("desc")) else "first"} for p in t["ports"] if p.get("sortkey")]
    return {"keys": keys}

def _aggregator(name, t):
    group, aggs = [], []
    for p in t["ports"]:
        expr = (p.get("expr") or "").strip()
        if p.get("group"):
            if expr not in ("", p["name"]):
                raise Unsupported(f"{name}: computed group-by port {p['name']}")
            group.append(p["name"])
        elif "OUTPUT" in p["porttype"]:
            m = re.fullmatch(r"(SUM|MIN|MAX|AVG|COUNT)\s*\(\s*(\w+)\s*\)", expr, re.I)
            if not m:
                raise Unsupported(f"{name}: aggregate expression {expr!r} on port {p['name']}")
            aggs.append({"name": p["name"], "function": m[1].lower(), "field": m[2]})
    if any((t["props"].get(k) or "").strip() for k in ("Filter Condition",)):
        raise Unsupported(f"{name}: aggregator filter")
    return {"group_by": group, "aggregates": aggs}

_READY = {"Source Definition", "Target Definition", "Source Qualifier", "Expression", "Filter", "Sorter", "Aggregator", "Lookup Procedure"}

def blockers(m, ir):
    """Every known obstacle in one mapping, not only the first one hit."""
    try:
        m = expand(m, ir)
    except KeyError as exc:
        return [str(exc)]
    found = {f"{i['type']} not supported" for i in m["instances"].values() if i["type"] not in _READY}
    for i in m["instances"].values():
        props = (m["transforms"].get(i["ref"]) or ir["reusable"].get(i["ref"]) or {}).get("props", {})
        found |= {f"{k} present" for k in ("Sql Query", "Source Filter", "Lookup Sql Override", "Lookup Source Filter", "User Defined Join")
                  if (props.get(k) or "").strip()}
    into = {}
    for a, _, c, _ in m["links"]:
        into.setdefault(c, set()).add(a)
    if any(len(v) > 1 for v in into.values()):
        found.add("several inputs into one transformation")
    return sorted(found)

_STRING = r"'(?:[^']|'')*'"
_BUILTIN = {"SYSDATE": "NOW()", "SYSTIMESTAMP": "NOW()", "SESSSTARTTIME": "$RUN_START"}
_TYPES = {"string": "string", "nstring": "string", "text": "string", "integer": "integer", "small integer": "integer",
          "bigint": "integer", "decimal": "decimal", "double": "decimal", "date/time": "timestamp"}

def expression(text, fields, notes, params=()):
    text = re.sub(f"({_STRING})|(?:--|//)[^\n\r]*", lambda m: m.group(1) or "", text).strip()
    text = re.sub(f"({_STRING})|\\b(?:SYSTIMESTAMP|SYSDATE)\\s*\\([^()]*\\)", lambda m: m.group(1) or "SYSTIMESTAMP", text, flags=re.I)
    tokens, out = _TOKEN.findall(text), []
    for i, t in enumerate(tokens):
        if t.startswith("$"):
            if t[2:] not in params or not t.startswith("$$"):
                raise Unsupported(f"undeclared parameter or session variable {t}")
            t = "$" + t[2:]
        elif t == ":":
            raise Unsupported(f":LKP/:SP reference in expression: {text}")
        elif re.match(r"[A-Za-z_]", t) and t.upper() not in _WORDS:
            call = "".join(tokens[i + 1:]).lstrip().startswith("(")
            if call and t.upper() not in ex.FUNCTIONS:
                raise Unsupported(f"function {t.upper()} has no DataFlowX equivalent")
            if not call and t not in fields:
                if t.upper() not in _BUILTIN:
                    raise Unsupported(f"unknown name {t!r} in expression")
                notes.append(f"{t} became {_BUILTIN[t.upper()]}: check time zone and precision")
                t = _BUILTIN[t.upper()]
        out.append(t)
    result = "".join(out)
    if "||" in result:
        notes.append(f"'||' differs: DataFlowX returns NULL if any part is NULL, PowerCenter does not: {text}")
    for f in ("DECODE", "INSTR", "TO_CHAR", "TO_DATE", "ADD_TO_DATE", "DATE_DIFF"):
        if re.search(rf"\b{f}\s*\(", result, re.I):
            notes.append(f"verify {f}: arguments and format codes may behave differently from PowerCenter")
    try:
        ex.parse(result)
    except Exception as exc:
        raise Unsupported(f"cannot translate {text!r}: {exc}")
    return result

def parameters(variables, assigned=()):
    out = []
    for v in variables:
        if v["isparam"] != "YES" and v["name"] in assigned:
            raise Unsupported(f"mapping variable {v['name']} changes between runs; not supported")
        p = {"name": v["name"].lstrip("$"), "type": _TYPES.get((v["type"] or "").lower())}
        if not p["type"]:
            raise Unsupported(f"parameter {v['name']} has datatype {v['type']}")
        if v["default"]:
            p["default"] = v["default"]
        out.append(p)
    return out

_MATCH = {"Use Any Value": "any", "Use First Value": "first", "Use Last Value": "last",
          "Use All Values": "all", "Report Error": "error"}

def _lookup(name, t, incoming, notes, connection):
    props = t["props"]
    for key in ("Lookup Sql Override", "Lookup Source Filter"):
        if (props.get(key) or "").strip():
            raise Unsupported(f"{name}: {key}")
    if props.get("Dynamic Lookup Cache") == "YES":
        raise Unsupported(f"{name}: dynamic lookup cache")
    table = (props.get("Lookup table name") or "").strip()
    schema = re.fullmatch(r"\$\$\w+\.(\w+)", table)
    if schema:
        table = schema[1]
        notes.append(f"{name}: schema parameter not resolved; confirm which schema holds {table} (upload the parameter file)")
    if not table or "$" in table:
        raise Unsupported(f"{name}: lookup table name {table!r} is empty or parameterised")
    looked = {p["name"] for p in t["ports"] if "LOOKUP" in p["porttype"]}
    feeds = {y: x for _, x, y in incoming}
    conditions = []
    for part in re.split(r"\s+AND\s+", (props.get("Lookup condition") or "").strip()):
        m = re.fullmatch(r"(\w+)\s*(<=|>=|!=|<>|=|<|>)\s*(\w+)", part)
        if not m or m[1] not in looked or m[3] not in feeds:
            raise Unsupported(f"{name}: lookup condition {part!r}")
        flip = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}   # engine order is: incoming OP lookup
        conditions.append({"input": feeds[m[3]], "operator": flip.get(m[2], m[2]), "lookup": m[1]})
    source = {"connection": connection, "object": table} if connection else {"type": "csv", "path": f"lookup_files/{table}.csv"}
    notes.append(f"{name}: check the lookup source {table}; text matching and NULL handling may differ")
    return {"source": source, "conditions": conditions,
            "return_fields": [{"field": p["name"]} for p in t["ports"] if "LOOKUP" in p["porttype"] and "OUTPUT" in p["porttype"]],
            "multiple_match": _MATCH.get(props.get("Lookup policy on multiple match"), "any"), "no_match": "null"}

def _mapping(m, ir, connection=None):
    m = expand(m, ir)
    notes, nodes, edges = [], [], []
    code = " ".join(p["expr"] or "" for t in [*m["transforms"].values(), *ir["reusable"].values()] for p in t["ports"])
    declared = parameters(m["variables"], set(re.findall(r"SET\w*VARIABLE\s*\(\s*(\$\$\w+)", code, re.I)))
    names = {p["name"] for p in declared}
    inst = m["instances"]
    # Source Qualifier: collapse into its source (only when it adds no logic)
    alias, queried = {}, set()
    for name, i in inst.items():
        if i["type"] == "Source Qualifier":
            t = m["transforms"].get(i["ref"]) or ir["reusable"][i["ref"]]
            query = (t["props"].get("Sql Query") or "").strip()
            if query:   # the SQ becomes the source; its SQL must be run on the source database
                queried.add(name)
                notes.append(f"{name}: SQL override is NOT run by DataFlowX. Extract its result to source_files/{name.split('/')[-1]}.csv. SQL: {query}")
                continue
            if any((t["props"].get(k) or "").strip() not in ("", "0", "NO")
                   for k in ("Sql Query", "User Defined Join", "Source Filter", "Select Distinct", "Number Of Sorted Ports", "Pre SQL", "Post SQL")):
                raise Unsupported(f"{name}: Source Qualifier SQL/filter/distinct/sort settings")
            feeders = {a for a, _, c, _ in m["links"] if c == name}
            if len(feeders) != 1:
                raise Unsupported(f"{name}: Source Qualifier with several sources")
            if any(x != y for a, x, c, y in m["links"] if c == name):
                raise Unsupported(f"{name}: renamed ports into Source Qualifier")
            alias[name] = feeders.pop()
    links = [(alias.get(a, a), x, c, y) for a, x, c, y in m["links"] if c not in alias]
    ids = {n: f"n{k}" for k, n in enumerate(n for n in inst if n not in alias
                                         and not any(a == n and c in queried for a, _, c, _ in m["links"]))}
    links = [l for l in links if l[2] not in queried]
    before = {}
    for a, _, c, _ in links:
        before.setdefault(c, set()).add(a)
    chained, siblings = {}, {}   # side-by-side lookups fed by the same step run one after another
    for n in ids:
        if inst[n]["type"] == "Lookup Procedure" and before.get(n):
            siblings.setdefault(frozenset(before[n]), []).append(n)
    for group in siblings.values():
        for first, second in zip(group, group[1:]):
            chained[second] = first
            before[second] = before[second] | {first}
    memo = {}
    def ancestors(n, seen=()):
        if n in seen:
            raise Unsupported("loop in the data flow")
        if n not in memo:
            memo[n] = set().union(*({p} | ancestors(p, (*seen, n)) for p in before.get(n, ())))
        return memo[n]
    order = sorted(ids, key=lambda n: len(ancestors(n)))
    skips = any(len(v) > 1 for v in before.values())   # fields travel past a step: every step must pass them on
    skips = skips or bool(chained)
    renamed, used = {}, set()
    for name in order:
        nid, i = ids[name], inst[name]
        incoming = [(a, renamed.get((a, x), x), y) for a, x, c, y in links if c == name]
        parents = {a for a, _, _ in incoming} | ({chained[name]} if name in chained else set())
        if len(parents) > 1:
            last = max(parents, key=lambda p: len(ancestors(p)))
            if parents - {last} - ancestors(last):
                raise Unsupported(f"{name}: joins separate data flows (Joiner or Union needed)")
            if any(inst[p]["type"] == "Aggregator" for p in ancestors(name)):
                raise Unsupported(f"{name}: fields bypass an Aggregator")
            parents = {last}
        kind = i["type"]
        if name in queried:
            used |= {x for a, x, _, _ in links if a == name}
            nodes.append({"id": nid, "type": "csv_source", "config": {"path": f"source_files/{name.split('/')[-1]}.csv"}})
            continue
        if kind == "Source Definition":
            src = ir["sources"].get(i["ref"]) or ir["sources"].get(ir["shortcuts"].get(i["ref"]))
            used |= {p["name"] for p in (src or {}).get("ports", [])}
            if not src:
                raise Unsupported(f"missing source definition {i['ref']}")
            nodes.append({"id": nid, "type": "csv_source", "config": {"path": f"source_files/{src['name']}.csv"}})
            notes.append(f"{name}: assign a connection/file; placeholder path used")
            continue
        if not parents:
            raise Unsupported(f"{name}: not connected")
        up = ids[parents.pop()]
        if kind == "Target Definition":
            nodes.append({"id": nid, "type": "csv_target", "config": {"path": f"target_files/{i['ref']}.csv", "strategy": "append",
                          "fields": [{"source": x, "target": y} for _, x, y in incoming]}})
            notes.append(f"{name}: assign a connection/file and load type")
            edges.append({"from": up, "to": nid})
            continue
        if kind != "Lookup Procedure" and any(x != y for _, x, y in incoming):   # adapter for renamed ports
            ports = [{"name": x, "input": True, **({"output": True} if x == y else {})} for _, x, y in incoming]
            ports += [{"name": y, "output": True, "expr": x} for _, x, y in incoming if x != y]
            config = {"ports": ports}
            if skips:
                if any(y in used for _, x, y in incoming if x != y):
                    raise Unsupported(f"{name}: a renamed port would overwrite a field still needed")
                used |= {y for _, x, y in incoming if x != y}
                config = {"outputs": [{"name": y, "expr": x} for _, x, y in incoming if x != y]}
            nodes.append({"id": nid + "_in", "type": "expression", "config": config})
            edges.append({"from": up, "to": nid + "_in"})
            up = nid + "_in"
        t = m["transforms"].get(i["ref"]) or ir["reusable"].get(i["ref"])
        if not t:
            raise Unsupported(f"{name}: {kind} definition not found ")
        fields = {p["name"] for p in t["ports"]}
        if kind == "Expression":
            ports = []
            for p in t["ports"]:
                flags = p["porttype"]
                port = {"name": p["name"]}
                if "VARIABLE" in flags:
                    port.update(variable=True, expr=expression(p["expr"], fields, notes, names))
                elif "INPUT" in flags:
                    port.update(input=True, **({"output": True} if "OUTPUT" in flags else {}))
                else:
                    port.update(output=True, expr=expression(p["expr"], fields, notes, names))
                ports.append(port)
            config = {"ports": ports}
            if skips:
                if any(p.get("variable") for p in ports):
                    raise Unsupported(f"{name}: variable ports in a flow where fields skip steps")
                outputs = [{"name": p["name"], "expr": p["expr"]} for p in ports if "expr" in p and p["expr"] != p["name"]]
                if any(o["name"] in used for o in outputs):
                    raise Unsupported(f"{name}: an output would overwrite a field still needed")
                used |= {o["name"] for o in outputs}
                config = {"outputs": outputs} if outputs else None
            nodes.append({"id": nid, "type": "expression", "config": config} if config else {"id": nid, "type": "filter", "config": {"condition": "TRUE"}})
        elif kind == "Filter":
            cond = expression(t["props"].get("Filter Condition") or "TRUE", fields, notes, names)
            nodes.append({"id": nid, "type": "filter", "config": {"condition": cond}})
        elif kind == "Sorter":
            nodes.append({"id": nid, "type": "sorter", "config": _sorter(name, t)})
        elif kind == "Aggregator":
            nodes.append({"id": nid, "type": "aggregator", "config": _aggregator(name, t)})
            notes.append(f"{name}: SUM and AVG need numeric input; a CSV file source supplies text")
        elif kind == "Lookup Procedure":
            config = _lookup(name, t, incoming, notes, connection)
            for rf in config["return_fields"]:
                if rf["field"] in used:
                    rf["output"] = renamed[(name, rf["field"])] = f"{name.split('/')[-1]}_{rf['field']}"
                used.add(rf.get("output", rf["field"]))
            nodes.append({"id": nid, "type": "lookup", "config": config})
        else:
            raise Unsupported(f"{name}: {kind} is not converted yet")
        edges.append({"from": up, "to": nid})
    return {"spec_version": "1.0", "name": m["name"], "parameters": declared, "nodes": nodes, "edges": edges}, notes

def convert(ir, connection=None, values=None):
    report = {"mappings": {}, "specs": {}, "missing": missing_dependencies(ir), "warnings": ir["warnings"],
              "not_converted": [f"{k[:-1]} {n}" for k in ("sessions", "worklets", "workflows") for n in ir[k]]}
    for name, m in ir["mappings"].items():
        try:
            found = values(name) if values else {}
            m = {**m, "transforms": {k: {**t, "props": dict(t["props"])} for k, t in m["transforms"].items()}}
            for t in m["transforms"].values():   # parameterised lookup table names
                table = t["props"].get("Lookup table name") or ""
                for key, val in sorted(found.items(), key=lambda kv: -len(kv[0])):
                    table = table.replace(key, val) if table else table
                if table:
                    t["props"]["Lookup table name"] = table
            spec, notes = _mapping(m, ir, connection)
            for p in spec["parameters"]:
                if "$$" + p["name"] in found and not re.search("pass|pwd|secret|token", p["name"], re.I):
                    p["default"] = found["$$" + p["name"]]
            report["specs"][name] = spec
            report["mappings"][name] = {"status": "Requires Manual Configuration", "notes": notes}
        except (Unsupported, KeyError, TypeError) as exc:
            report["mappings"][name] = {"status": "Unsupported", "notes": [str(exc)], "blockers": blockers(m, ir)}
    return report
