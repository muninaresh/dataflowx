"""IR -> DataFlowX spec. A mapping is emitted only when ALL of its logic converts; nothing is dropped silently."""
import re

from .. import expression as ex
from .mapplets import expand
from .powercenter import missing_dependencies

_TOKEN = re.compile(r"'(?:[^']|'')*'|\$\$?[A-Za-z_]\w*|[A-Za-z_]\w*|\s+|.", re.S)
_WORDS = {"AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE"}

class Unsupported(Exception):
    pass

_STRING = r"'(?:[^']|'')*'"
_BUILTIN = {"SYSDATE": "NOW()", "SYSTIMESTAMP": "NOW()", "SESSSTARTTIME": "$RUN_START"}
_TYPES = {"string": "string", "nstring": "string", "text": "string", "integer": "integer", "small integer": "integer",
          "bigint": "integer", "decimal": "decimal", "double": "decimal", "date/time": "timestamp"}

def expression(text, fields, notes, params=()):
    text = re.sub(f"({_STRING})|(?:--|//)[^\n\r]*", lambda m: m.group(1) or "", text).strip()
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
    alias = {}
    for name, i in inst.items():
        if i["type"] == "Source Qualifier":
            t = m["transforms"][i["ref"]]
            if any((v or "").strip() not in ("", "0", "NO") for v in t["props"].values()):
                raise Unsupported(f"{name}: Source Qualifier SQL/filter/distinct/sort settings")
            feeders = {a for a, _, c, _ in m["links"] if c == name}
            if len(feeders) != 1:
                raise Unsupported(f"{name}: Source Qualifier with several sources")
            if any(x != y for a, x, c, y in m["links"] if c == name):
                raise Unsupported(f"{name}: renamed ports into Source Qualifier")
            alias[name] = feeders.pop()
    links = [(alias.get(a, a), x, c, y) for a, x, c, y in m["links"] if c not in alias]
    ids = {n: f"n{k}" for k, n in enumerate(n for n in inst if n not in alias)}
    for name, nid in ids.items():
        i = inst[name]
        incoming = [(a, x, y) for a, x, c, y in links if c == name]
        parents = {a for a, _, _ in incoming}
        if len(parents) > 1:
            raise Unsupported(f"{name}: more than one upstream transformation")
        kind = i["type"]
        if kind == "Source Definition":
            src = ir["sources"].get(i["ref"]) or ir["sources"].get(ir["shortcuts"].get(i["ref"]))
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
            nodes.append({"id": nid + "_in", "type": "expression", "config": {"ports": ports}})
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
            nodes.append({"id": nid, "type": "expression", "config": {"ports": ports}})
        elif kind == "Filter":
            cond = expression(t["props"].get("Filter Condition") or "TRUE", fields, notes, names)
            nodes.append({"id": nid, "type": "filter", "config": {"condition": cond}})
        elif kind == "Lookup Procedure":
            nodes.append({"id": nid, "type": "lookup", "config": _lookup(name, t, incoming, notes, connection)})
        else:
            raise Unsupported(f"{name}: {kind} is not converted yet")
        edges.append({"from": up, "to": nid})
    return {"spec_version": "1.0", "name": m["name"], "parameters": declared, "nodes": nodes, "edges": edges}, notes

def convert(ir, connection=None):
    report = {"mappings": {}, "specs": {}, "missing": missing_dependencies(ir), "warnings": ir["warnings"],
              "not_converted": [f"{k[:-1]} {n}" for k in ("sessions", "worklets", "workflows") for n in ir[k]]}
    for name, m in ir["mappings"].items():
        try:
            spec, notes = _mapping(m, ir, connection)
            report["specs"][name] = spec
            report["mappings"][name] = {"status": "Requires Manual Configuration", "notes": notes}
        except (Unsupported, KeyError, TypeError) as exc:
            report["mappings"][name] = {"status": "Unsupported", "notes": [str(exc)]}
    return report
