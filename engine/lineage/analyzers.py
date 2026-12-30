"""Transformation Lineage Analyzers (M28): how ONE output column of ONE transformation is made.

Every analyzer answers the same question: "for output column `col` leaving output `out_port` of this node, which input columns does
it read, and how?". It returns a Contribution (kind, expression, dependencies on input columns, extra facts) and never walks the
graph itself: the resolver (resolver.py) follows the dependencies to the upstream nodes. The settings read here are exactly the
ones the engine's operators read (engine/ops*.py), so the lineage follows what actually runs.

A new transformation is supported by adding one function and registering it with @analyzer("type").
"""
import re

from . import expr_deps

# role of a dependency: "value" = the column's value is made from it; everything else only decides WHICH rows reach / how they combine.
VALUE = "value"
ROLE_LABELS = {"value": "value", "condition": "filter condition", "group": "group by", "join": "join condition", "lookup_condition": "lookup condition",
               "partition": "partition by", "order": "order by", "key": "key", "exists": "existence condition", "validation": "validation rule",
               "pivot_key": "pivot key", "route": "routing condition"}

TYPE_LABELS = {
    "source": "Source", "csv_source": "Source (CSV, legacy)", "pg_source": "Source (PostgreSQL, legacy)", "mysql_source": "Source (MySQL, legacy)",
    "target": "Target", "csv_target": "Target (CSV, legacy)", "pg_target": "Target (PostgreSQL, legacy)", "mysql_target": "Target (MySQL, legacy)",
    "mapplet_input": "Mapplet input", "mapplet_output": "Mapplet output", "filter": "Filter", "expression": "Expression", "joiner": "Joiner", "aggregator": "Aggregator", "sorter": "Sorter", "hash_key": "Hash Key",
    "surrogate_key": "Surrogate Key", "remove_null_rows": "Remove Null Rows", "deduplicate": "Deduplicate", "row_existence": "Row Existence",
    "data_validation": "Data Validation", "pivot": "Pivot", "unpivot": "Unpivot", "normalizer": "Normalizer", "sequence_generator": "Sequence Generator", "stored_procedure": "Stored Procedure", "flatten": "Flatten / Explode", "lookup": "Lookup",
    "router": "Router", "window": "Window", "rank": "Rank", "union": "Union", "sql_transform": "SQL Transformation", "web_service": "Web Service", "transaction_control": "Transaction Control", "masking": "Masking",
}
SOURCE_TYPES = ("source", "csv_source", "pg_source", "mysql_source")
TARGET_TYPES = ("target", "csv_target", "pg_target", "mysql_target")
# input ports of a node type, in the order the designer shows them (the first one is where an unnamed link goes)
IN_PORTS = {"joiner": ("left", "right"), "row_existence": ("primary", "reference"), "union": ("in",)}


class Dep:
    """One input column a Contribution reads. in_port "$" is a mapping parameter / system variable (column = its name)."""
    __slots__ = ("in_port", "column", "role")

    def __init__(self, in_port, column, role=VALUE):
        self.in_port, self.column, self.role = in_port, column, role

    def key(self):
        return (self.in_port, self.column, self.role)


class Contribution:
    def __init__(self, kind, expression=None, deps=None, props=None, origin=None, notes=None, description=None, unresolved=None, assumed=None):
        self.kind = kind                    # direct, renamed, derived, calculated, conditional, aggregated, lookup, joined, constant, generated, window, validation ...
        self.expression = expression        # text shown for this output port
        self.deps = []
        for d in deps or []:
            self.add(d)
        self.props = props or {}            # facts about this output port (group, conditions, chain ...)
        self.origin = origin                # "constant" | "system" | "generated": the value is created here, no input column supplies it
        self.notes = notes or []
        self.description = description
        self.unresolved = unresolved        # message when the column cannot be explained at all
        self.assumed = assumed              # message when a guess was needed (the result is then only partially resolved)

    def add(self, dep):
        if not any(d.key() == dep.key() for d in self.deps):
            self.deps.append(dep)
        return self


ANALYZERS = {}


def analyzer(*types):
    def reg(fn):
        for t in types:
            ANALYZERS[t] = fn
        return fn
    return reg


def _ci_find(names, wanted):
    """The name in `names` that equals `wanted` (exactly, else ignoring case); None when absent or `names` is unknown."""
    if names is None:
        return None
    if wanted in names:
        return wanted
    low = str(wanted).lower()
    return next((n for n in names if str(n).lower() == low), None)


def _text_deps(text, in_port, role, c, scope=None):
    """Dependencies of an expression: every field it uses (on `in_port`, or where `scope(field)` says) and every $parameter."""
    info = expr_deps.analyze(text)
    for f in info["fields"]:
        port, name = scope(f) if scope else (in_port, f)
        c.add(Dep(port, name, role))
    for p in info["params"]:
        c.add(Dep("$", p, role))
    if not info["ok"]:
        c.notes.append(f"the expression could not be fully parsed ({info['error']}): the names it mentions are listed")
    return info


def _passthrough(col, in_port="in", kind="direct", **kw):
    return Contribution(kind, deps=[Dep(in_port, col)], **kw)


def _cond_deps(c, text, in_port, role, scope=None):
    if isinstance(text, str) and text.strip():
        _text_deps(text, in_port, role, c, scope)


# ----------------------------------------------------------------------------------------------------------- sources and targets
@analyzer(*SOURCE_TYPES)
def source_(ix, node, out_port, col):
    return Contribution("source", origin="source", props={"source_column": col})


@analyzer(*TARGET_TYPES)
def target_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    mapping = cfg.get("fields")
    if isinstance(mapping, list) and mapping:
        hit = next((m for m in mapping if isinstance(m, dict) and str(m.get("target")) == col), None) or \
            next((m for m in mapping if isinstance(m, dict) and str(m.get("target", "")).lower() == col.lower()), None)
        if not hit:
            return Contribution("unresolved", unresolved=f"target column {col} is not mapped to any incoming field")
        if not hit.get("source"):
            return Contribution("unresolved", unresolved=f"target column {col} has no source field selected in the target's column mapping")
        src = hit["source"]
        return Contribution("direct" if src == col else "renamed", deps=[Dep("in", src)], expression=src if src != col else None,
                            description=f"loaded from incoming field {src}")
    return _passthrough(col, description="every incoming field is loaded under its own name")


# ----------------------------------------------------------------------------------------------------------- Expression
@analyzer("expression")
def expression_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    if isinstance(cfg.get("ports"), list):
        return _expr_ports(ix, cfg["ports"], col)
    return _expr_legacy(ix, cfg, col)


def _port_map(ports):
    return {p["name"]: p for p in ports if isinstance(p, dict) and isinstance(p.get("name"), str)}


def _expand_local(name, ports, c, chain, seen, input_names, node_fields=None):
    """Dependencies of port `name`: its expression's fields; a field that is a variable / output port above it is expanded in place."""
    p = ports.get(name)
    expr = p.get("expr") if p else None
    info = expr_deps.analyze(expr)
    if not info["ok"]:
        c.notes.append(f"port {name}: expression could not be fully parsed ({info['error']})")
    for f in info["fields"]:
        q = ports.get(f)
        if q is not None and (q.get("variable") or (q.get("output") and not q.get("input") and q.get("expr"))):
            if f not in seen:
                seen.add(f)
                chain.append({"port": f, "expression": q.get("expr"), "kind": "variable" if q.get("variable") else "output"})
                _expand_local(f, ports, c, chain, seen, input_names)
        else:
            c.add(Dep("in", f))
    for pr in info["params"]:
        c.add(Dep("$", pr))
    return info


def _expr_ports(ix, plist, col):
    ports = _port_map(plist)
    p = ports.get(col)
    if p is None or not (p.get("output") or p.get("variable")):
        return Contribution("unresolved", unresolved=f"{col} is not an output port of this Expression")
    if p.get("input") and not p.get("variable") and not p.get("expr"):
        return _passthrough(col, description="passed through unchanged")
    if not p.get("expr"):
        return Contribution("unresolved", unresolved=f"output port {col} has no expression")
    c = Contribution("calculated", expression=p["expr"], props={"datatype": p.get("type")})
    chain = []
    info = _expand_local(col, ports, c, chain, {col}, None)
    c.props["chain"] = list(reversed(chain))
    if info["kind"] == "constant" and not chain:
        c.kind, c.origin = "constant", "constant"
        c.description = "a constant value"
    elif info["kind"] == "parameter" and not chain:
        c.kind = "derived"
    elif info["kind"] == "direct" and not chain:
        c.kind = "renamed" if c.deps and c.deps[0].column != col else "direct"
    elif any(x["expression"] and expr_deps.analyze(x["expression"])["kind"] == "conditional" for x in chain) or info["kind"] == "conditional":
        c.kind = "conditional"
    if c.deps == [] and not c.origin and info["params"]:
        c.kind = "derived"
    # the engine's name for the case where nothing but constants and parameters are read
    if not c.deps and not info["params"] and not c.origin:
        c.kind, c.origin = "constant", "constant"
    return c


def _expr_legacy(ix, cfg, col):
    outs = [o for o in (cfg.get("outputs") or []) if isinstance(o, dict) and o.get("name")]
    by = {o["name"]: o for o in outs}
    if col not in by:
        return _passthrough(col, description="passed through unchanged")
    c = Contribution("calculated", expression=by[col].get("expr"), props={"datatype": by[col].get("type")})
    chain, seen = [], {col}

    def expand(name):
        info = expr_deps.analyze(by[name].get("expr"))
        for f in info["fields"]:
            if f in by and f not in seen:
                seen.add(f)
                chain.append({"port": f, "expression": by[f].get("expr"), "kind": "output"})
                expand(f)
            elif f not in by:
                c.add(Dep("in", f))
        for p in info["params"]:
            c.add(Dep("$", p))
        return info
    info = expand(col)
    c.props["chain"] = list(reversed(chain))
    if not c.deps and not info["params"]:
        c.kind, c.origin = "constant", "constant"
    elif info["kind"] == "conditional":
        c.kind = "conditional"
    return c


# ----------------------------------------------------------------------------------------------------------- row-level transformations
@analyzer("mapplet_input", "mapplet_output")
def mapplet_port_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    if node["type"] == "mapplet_input":
        upstream = cfg.get("map", {}).get(col, col)
    else:
        upstream = next((p.get("from") or p["name"] for p in cfg.get("ports", []) if p["name"] == col), col)
    return _passthrough(upstream, description="Mapplet port")


@analyzer("filter")
def filter_(ix, node, out_port, col):
    cond = (node.get("config") or {}).get("condition")
    c = _passthrough(col, description="passed through unchanged; the filter only decides which rows continue")
    c.props.update(condition=cond, effect="row eligibility")
    _cond_deps(c, cond, "in", "condition")
    return c


@analyzer("transaction_control")
def transaction_control_(ix, node, out_port, col):
    """M34: every field passes through unchanged; the expression only decides where transactions are committed or rolled back."""
    c = _passthrough(col, description="passed through unchanged; Transaction Control only decides when the target commits or rolls back")
    c.props.update(expression=(node.get("config") or {}).get("expression"), effect="transaction boundaries")
    return c


@analyzer("masking")
def masking_(ix, node, out_port, col):
    """M35: a masked column is DERIVED from the column it masks (never copied unchanged); constant replacement and NULL masking no longer depend on it.
    The condition columns of a rule are listed with the role 'condition'. Only the settings of the engine's masking operator are read."""
    cfg = node.get("config") or {}
    rule = next((r for r in (cfg.get("rules") or []) if isinstance(r, dict) and r.get("enabled", True) is not False and (r.get("output") or r.get("column")) == col), None)
    if rule is None:
        return _passthrough(col, description="passed through unchanged (no masking rule for this column)")
    tech = rule.get("technique")
    src = rule.get("column")
    label = (tech or "").replace("_", " ")
    if tech == "constant":
        return Contribution("constant", origin="constant", expression=repr(rule.get("value")), description="replaced by a constant (irreversible masking)", props={"technique": tech})
    if tech == "null":
        return Contribution("constant", origin="constant", expression="NULL", description="replaced by NULL (irreversible masking)", props={"technique": tech})
    c = Contribution("derived", expression=f"MASK[{label}]({src})", description="masked (irreversible: the original value cannot be recovered from the result)",
                     props={"technique": tech, "mode": cfg.get("mode", "random")})
    c.add(Dep("in", src))
    conds = [rule.get("condition")] + [b.get("condition") for b in (rule.get("branches") or []) if isinstance(b, dict)]
    for text in conds:
        _cond_deps(c, text, "in", "condition")
    return c


@analyzer("sorter")
def sorter_(ix, node, out_port, col):
    keys = (node.get("config") or {}).get("keys") or []
    c = _passthrough(col, description="passed through unchanged; the sorter only changes the row order")
    c.props["sort_keys"] = [f"{k.get('field')} {str(k.get('order', 'asc')).upper()}" for k in keys if isinstance(k, dict)]
    return c


@analyzer("union")
def union_(ix, node, out_port, col):
    n = len(ix.links(node["id"], "in"))
    c = _passthrough(col, kind="direct", description=f"combined by name from {n} inputs")
    c.props["inputs"] = n
    return c


@analyzer("router")
def router_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    groups = [g for g in (cfg.get("groups") or []) if isinstance(g, dict) and g.get("name")]
    mode = cfg.get("mode", "all_matches")
    c = _passthrough(col, description=f"passed through unchanged to group {out_port}")
    c.props.update(group=out_port, mode=mode, effect="row routing")

    def conds(g):
        return [x.get("expr") for x in (g.get("conditions") or []) if isinstance(x, dict) and x.get("expr")]
    mine = next((g for g in groups if g["name"] == out_port), None)
    if out_port == "default":
        relevant = groups
        c.props["group_condition"] = "rows that match no other group"
    elif mine:
        relevant = [mine] if mode != "first_match" else groups[:groups.index(mine) + 1]
        joiner = " OR " if mine.get("match") == "any" else " AND "
        c.props["group_condition"] = joiner.join(conds(mine))
        c.props["match"] = mine.get("match", "all")
    else:
        return Contribution("unresolved", unresolved=f"the Router has no output group named {out_port}")
    for g in relevant:
        for text in conds(g):
            _cond_deps(c, text, "in", "route")
    return c


@analyzer("remove_null_rows")
def remove_null_rows_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    c = _passthrough(col, description="passed through unchanged; rows with empty values are removed or set aside")
    c.props.update(columns=cfg.get("columns") or [], remove_when=cfg.get("remove_when", "any"), effect="row eligibility")
    for f in cfg.get("columns") or []:
        c.add(Dep("in", f, "condition"))
    return c


@analyzer("deduplicate")
def deduplicate_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    c = _passthrough(col, description="passed through unchanged; duplicate rows are discarded or routed away")
    c.props.update(keep=cfg.get("keep", "first"), scope=cfg.get("scope", "columns"), effect="row eligibility")
    keys = cfg.get("columns") or []
    if cfg.get("scope") == "row":
        names = ix.fields(node["id"], "in")
        if names is None:
            c.notes.append("the key is the whole row, but the incoming column list is not known, so the key columns are not listed")
        keys = [n for n in (names or []) if n not in (cfg.get("exclude") or [])]
    c.props["key_columns"] = keys
    for f in keys:
        c.add(Dep("in", f, "key"))
    if cfg.get("value_column"):
        c.add(Dep("in", cfg["value_column"], "key"))
    for k in (cfg.get("sort") or []):
        if isinstance(k, dict) and k.get("field"):
            c.add(Dep("in", k["field"], "key"))
    return c


@analyzer("row_existence")
def row_existence_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    c = _passthrough(col, in_port="primary", description="passed through from the primary input; the reference input only decides which rows are kept")
    mode = cfg.get("mode", "exists")
    c.props.update(mode=mode, effect="row eligibility", logic=cfg.get("logic", "and"))
    parts = []
    for cond in cfg.get("conditions") or []:
        if isinstance(cond, dict) and cond.get("primary") and cond.get("reference"):
            c.add(Dep("primary", cond["primary"], "exists"))
            c.add(Dep("reference", cond["reference"], "exists"))
            parts.append(f"primary.{cond['primary']} {cond.get('operator', '=')} reference.{cond['reference']}")
    if cfg.get("expression"):
        prefix = cfg.get("reference_prefix", "REF_")
        info = _text_deps(cfg["expression"], "primary", "exists", c, scope=lambda f: ("reference", f[len(prefix):]) if f.startswith(prefix) else ("primary", f))
        parts.append(cfg["expression"])
    c.props["conditions"] = parts
    return c


@analyzer("data_validation")
def data_validation_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    meta = cfg.get("metadata") or {}
    names = {v.strip(): k for k, v in meta.items() if isinstance(v, str) and v.strip()}
    rules = [r for r in (cfg.get("rules") or []) if isinstance(r, dict)]
    if col in names:
        c = Contribution("validation", description=f"validation result ({names[col]}) created by the Data Validation rules", origin="generated")
        c.props["rules"] = [{"name": r.get("name"), "type": r.get("type"), "column": r.get("column")} for r in rules]
        for r in rules:
            if r.get("column"):
                c.add(Dep("in", r["column"], "validation"))
            if r.get("type") == "expression" and r.get("expression"):
                _text_deps(r["expression"], "in", "validation", c)
        return c
    c = _passthrough(col, description="passed through unchanged; records that fail the rules are routed, discarded or flagged")
    c.props.update(invalid_rows=cfg.get("invalid_rows", "route"), effect="row eligibility", rules=[{"name": r.get("name"), "type": r.get("type"), "column": r.get("column")} for r in rules])
    for r in rules:
        if r.get("column"):
            c.add(Dep("in", r["column"], "validation"))
    return c


@analyzer("surrogate_key")
def surrogate_key_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    if col == cfg.get("output"):
        c = Contribution("generated", origin="generated", description="a running number created by this transformation (not read from any column)")
        c.props.update(start=cfg.get("start", 1), step=cfg.get("step", 1))
        return c
    return _passthrough(col, description="passed through unchanged")


@analyzer("stored_procedure")
def stored_procedure_(ix, node, out_port, col):
    """M38: an OUT / INOUT / RETURN value or a result-set column is computed by the database procedure from the values it was given: it depends on every
    incoming field mapped to an input parameter (what the procedure does with them is the database's business, so the column is derived, not traced
    inside the procedure). Every other column passes through unchanged."""
    cfg = node.get("config") or {}
    params = [p for p in (cfg.get("parameters") or []) if isinstance(p, dict)]
    out_of = {(p.get("output_field") or p.get("name")): p for p in params if str(p.get("direction") or "in").lower() in ("out", "inout", "return")}
    res_of = {(c.get("output_field") or c.get("name")): c for c in (cfg.get("result_columns") or []) if isinstance(c, dict)} if cfg.get("result_handling") == "rows" else {}
    if col not in out_of and col not in res_of:
        return _passthrough(col, description="passed through unchanged")
    routine = ".".join(x for x in (cfg.get("schema"), cfg.get("procedure")) if x) or "the stored procedure"
    is_param = col in out_of
    c = Contribution("derived", expression=f"{routine}(...)", description=("returned by the stored procedure as " + str(out_of[col].get("direction") or "out").upper() + " value" if is_param
                                                                          else "a column of the result set returned by the stored procedure"),
                     props={"routine": routine, "direction": str(out_of[col].get("direction") or "out").upper() if is_param else "RESULT SET"})
    for p in params:
        if str(p.get("direction") or "in").lower() in ("in", "inout"):
            if p.get("source") == "field" and p.get("value"):
                c.add(Dep("in", p["value"], "parameter"))
            elif p.get("source") == "expression" and p.get("value"):
                _text_deps(p["value"], "in", "parameter", c)
    return c


@analyzer("sequence_generator")
def sequence_generator_(ix, node, out_port, col):
    """M37: NEXTVAL and CURRVAL are generated here (no input column supplies them); every other column passes through unchanged."""
    cfg = node.get("config") or {}
    nv, cv = cfg.get("nextval_field") or "NEXTVAL", cfg.get("currval_field", "CURRVAL")
    cv = "CURRVAL" if cv is None else cv
    if col == nv or (cv and col == cv):
        c = Contribution("generated", origin="generated", description=("a sequence number created by this transformation (not read from any column)" if col == nv
                                                                       else "the current value of the sequence: the number the same record received as NEXTVAL"))
        c.props.update(start_value=cfg.get("start_value", 1), increment_by=cfg.get("increment_by", 1), port="NEXTVAL" if col == nv else "CURRVAL")
        return c
    return _passthrough(col, description="passed through unchanged")


@analyzer("hash_key")
def hash_key_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    if col != cfg.get("output"):
        return _passthrough(col, description="passed through unchanged")
    scope = cfg.get("scope", "columns")
    cols = list(cfg.get("columns") or [])
    c = Contribution("derived", props={"algorithm": cfg.get("algorithm", "sha256"), "scope": scope})
    if scope == "row":
        names = ix.fields(node["id"], "in")
        if names is None:
            c.notes.append("the hash covers every incoming field, but the incoming column list is not known, so its columns cannot be listed")
            c.assumed = "the incoming columns are not known, so only part of this hash's inputs may be shown"
        cols = [n for n in (names or []) if n not in (cfg.get("exclude") or [])]
    c.expression = f"{str(cfg.get('algorithm', 'sha256')).upper()}({', '.join(cols)})"
    for f in cols:
        c.add(Dep("in", f))
    return c


# ----------------------------------------------------------------------------------------------------------- aggregation, window, reshape
@analyzer("aggregator")
def aggregator_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    group_by = [g for g in (cfg.get("group_by") or []) if isinstance(g, str)]
    aggs = {a.get("name"): a for a in (cfg.get("aggregates") or []) if isinstance(a, dict) and a.get("name")}
    if col in aggs:
        a = aggs[col]
        fn, f = str(a.get("function", "")).lower(), a.get("field")
        c = Contribution("aggregated", props={"function": fn.upper(), "group_by": group_by, "aggregation": fn})
        if fn == "count_all":
            c.expression, c.origin = "COUNT(*)", "generated"
            c.description = "counts the rows of each group"
        else:
            c.expression = f"{fn.upper()}({f})"
            if f:
                c.add(Dep("in", f))
            else:
                c.unresolved = f"aggregate {col} has no field"
        for g in group_by:
            c.add(Dep("in", g, "group"))
        return c
    if col in group_by:
        c = _passthrough(col, description="a group-by column: passed through, one row per distinct value")
        c.props.update(group_by=group_by, group_key=True)
        return c
    return Contribution("unresolved", unresolved=f"{col} is neither a group-by column nor an aggregate of this Aggregator")


@analyzer("window")
def window_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    funcs = {f.get("name"): f for f in (cfg.get("functions") or []) if isinstance(f, dict) and f.get("name")}
    if col not in funcs:
        return _passthrough(col, description="passed through unchanged")
    f = funcs[col]
    fn, field = str(f.get("function", "")).upper(), f.get("field")
    part = [x for x in (cfg.get("partition_by") or []) if isinstance(x, str)]
    order = [k for k in (cfg.get("order_by") or []) if isinstance(k, dict) and k.get("field")]
    args = ", ".join(str(x) for x in (field, f.get("offset") if f.get("function") in ("lag", "lead") else None) if x not in (None, ""))
    over = " ".join(x for x in (f"PARTITION BY {', '.join(part)}" if part else "", f"ORDER BY {', '.join(k['field'] + ' ' + str(k.get('order', 'asc')).upper() for k in order)}" if order else "") if x)
    c = Contribution("window", expression=f"{fn}({args}) OVER ({over})", props={"function": fn, "partition_by": part, "order_by": [k["field"] for k in order]})
    if field:
        c.add(Dep("in", field))
    for p in part:
        c.add(Dep("in", p, "partition"))
    for k in order:
        c.add(Dep("in", k["field"], "order"))
    if not c.deps:
        c.origin = "generated"
    return c


@analyzer("rank")
def rank_(ix, node, out_port, col):
    """M32: the rank field is a window calculation (RANK / DENSE_RANK / ROW_NUMBER OVER ...); every other field passes through."""
    cfg = node.get("config") or {}
    if col != (cfg.get("output") or "RANK"):
        return _passthrough(col, description="passed through unchanged")
    fn = str(cfg.get("function") or "rank").upper()
    part = [x for x in (cfg.get("partition_by") or []) if isinstance(x, str)]
    order = [k for k in (cfg.get("order_by") or []) if isinstance(k, dict) and k.get("field")]
    over = " ".join(x for x in (f"PARTITION BY {', '.join(part)}" if part else "", f"ORDER BY {', '.join(k['field'] + ' ' + str(k.get('order', 'asc')).upper() for k in order)}" if order else "") if x)
    c = Contribution("window", expression=f"{fn}() OVER ({over})", props={"function": fn, "partition_by": part, "order_by": [k["field"] for k in order]})
    for p in part:
        c.add(Dep("in", p, "partition"))
    for k in order:
        c.add(Dep("in", k["field"], "order"))
    if not c.deps:
        c.origin = "generated"
    return c


@analyzer("pivot")
def pivot_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    group_by = [g for g in (cfg.get("group_by") or []) if isinstance(g, str)]
    if col in group_by:
        return _passthrough(col, description="a group-by column: passed through")
    from ..ops_reshape import _derived_column
    key, value, fn = cfg.get("pivot_key"), cfg.get("value"), str(cfg.get("function", "sum")).upper()
    for item in cfg.get("pivot_values") or []:
        if not isinstance(item, dict) or "value" not in item:
            continue
        name = item.get("column") or _derived_column("NULL" if item["value"] is None else str(item["value"]))
        if name == col:
            c = Contribution("aggregated", expression=f"{fn}({value if fn != 'COUNT_ALL' else '*'}) WHERE {key} = {item['value']!r}", props={"function": fn, "pivot_key": key, "pivot_value": item["value"], "group_by": group_by})
            if value and fn != "COUNT_ALL":
                c.add(Dep("in", value))
            c.add(Dep("in", key, "pivot_key"))
            for g in group_by:
                c.add(Dep("in", g, "group"))
            if not value or fn == "COUNT_ALL":
                c.origin = "generated"
            return c
    if col and col == cfg.get("other_column"):
        c = Contribution("aggregated", expression=f"{fn}({value}) WHERE {key} is not a listed pivot value", props={"function": fn, "pivot_key": key})
        if value:
            c.add(Dep("in", value))
        c.add(Dep("in", key, "pivot_key"))
        for g in group_by:
            c.add(Dep("in", g, "group"))
        return c
    return Contribution("unresolved", unresolved=f"{col} is not an output column of this Pivot")


@analyzer("unpivot")
def unpivot_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    cols = [x for x in (cfg.get("columns") or []) if isinstance(x, str)]
    name_col, value_col = cfg.get("name_column", "ATTRIBUTE"), cfg.get("value_column", "VALUE")
    labels = cfg.get("labels") or {}
    if col == value_col:
        c = Contribution("derived", expression=f"value of {' / '.join(cols)}", props={"unpivoted_columns": cols}, description="each row takes the value of one of the unpivoted columns")
        for x in cols:
            c.add(Dep("in", x))
        return c
    if col == name_col:
        return Contribution("generated", origin="generated", props={"unpivoted_columns": cols, "labels": labels},
                            description="holds the NAME of the unpivoted column each row came from (" + ", ".join(labels.get(x) or x for x in cols) + ")")
    keep = cfg.get("id_columns")
    if keep is None or col in keep:
        return _passthrough(col, description="an identifier column, repeated on each unpivoted row")
    return Contribution("unresolved", unresolved=f"{col} is not an output column of this Unpivot")


@analyzer("normalizer")
def normalizer_(ix, node, out_port, col):
    """M36: kept fields pass through (repeated on every row of the record); an output field is DERIVED from the repeating columns of its
    group(s); the group, source and occurrence fields are generated by the Normalizer."""
    cfg = node.get("config") or {}
    groups = [g for g in (cfg.get("groups") or []) if isinstance(g, dict) and g.get("enabled", True) is not False]

    def cols_of(g):
        out = []
        for x in g.get("columns") or []:
            n = x if isinstance(x, str) else (x.get("column") if isinstance(x, dict) and x.get("enabled", True) is not False else None)
            if isinstance(n, str) and n:
                out.append(n)
        return out

    owners = [g for g in groups if (g.get("output") or g.get("name")) == col]
    if owners:
        cols = [x for g in owners for x in cols_of(g)]
        c = Contribution("derived", expression=f"value of {' / '.join(cols)}", props={"normalized_columns": cols, "groups": [g.get("name") for g in owners]},
                         description="each output row takes the value of one repeating column of the group")
        for x in cols:
            c.add(Dep("in", x))
        return c
    if col and col == cfg.get("group_field"):
        return Contribution("generated", origin="generated", props={"groups": [g.get("name") for g in groups]}, description="holds the identifier of the repeating group each row came from")
    if col and col == cfg.get("source_field"):
        return Contribution("generated", origin="generated", props={"normalized_columns": [x for g in groups for x in cols_of(g)]},
                            description="holds the NAME of the input column each row came from")
    if col and col == cfg.get("occurrence_field", "OCCURRENCE"):
        return Contribution("generated", origin="generated", description="holds the occurrence number of the repeating value (1, 2, 3 ...)")
    used = {x for g in groups for x in cols_of(g)}
    if col in used:
        return Contribution("unresolved", unresolved=f"{col} is a repeating column of this Normalizer: it is not an output column")
    return _passthrough(col, description="a field that does not repeat; it is copied to every output row of the record")


@analyzer("flatten")
def flatten_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    src = cfg.get("source")
    from .. import jsonx
    delim, prefix = cfg.get("delimiter", "_"), cfg.get("prefix", "")
    for column in cfg.get("columns") or []:
        if not isinstance(column, dict) or column.get("include") is False:
            continue
        path = column.get("path")
        name = column.get("name")
        if not name:
            try:
                from ..ops_flatten import _steps
                steps, problem = _steps(path if path != "" else "$")
                name = None if problem else jsonx.column_name(steps, delim, prefix)
            except Exception:
                name = None
        if name == col:
            c = Contribution("derived", expression=f"{src} → {path or '$'}", props={"json_path": path, "type": column.get("type", "auto"), "root": cfg.get("root", "")},
                             description=f"read from the JSON in {src} at path {path or '$'}")
            if src:
                c.add(Dep("in", src))
            else:
                c.unresolved = "the Flatten has no source field"
            return c
    for arr in cfg.get("explode") or []:
        if isinstance(arr, dict) and arr.get("index_field") == col:
            c = Contribution("derived", expression=f"position inside array {arr.get('path')}", description="the position of the element inside the exploded array")
            if src:
                c.add(Dep("in", src))
            return c
    return _passthrough(col, description="passed through unchanged")


# ----------------------------------------------------------------------------------------------------------- Joiner
def _join_side(ix, node, col, lport="left", rport="right"):
    """(side, input column name, assumed?) for an output column of a Joiner."""
    cfg = node.get("config") or {}
    cols = cfg.get("output_columns")
    if isinstance(cols, list):
        for o in cols:
            if isinstance(o, dict) and o.get("include", True) and (o.get("output") or o.get("name")) == col:
                return o.get("side"), o.get("name"), False
        return None, None, False
    prefix = cfg.get("right_prefix", "right_")
    lf, rf = ix.fields(node["id"], lport), ix.fields(node["id"], rport)
    stripped = col[len(prefix):] if col.startswith(prefix) else None
    if _ci_find(lf, col):
        return "left", _ci_find(lf, col), False
    if lf is not None and rf is not None:                      # both column lists are known: exact
        if stripped and _ci_find(rf, stripped):
            return "right", _ci_find(rf, stripped), False
        if _ci_find(rf, col):
            return "right", _ci_find(rf, col), False
        return None, None, False
    if lf is not None:                                         # not on the left; the right list is not known
        return "right", stripped or col, True
    if rf is not None:                                         # the left list is not known
        if stripped and _ci_find(rf, stripped):
            return "right", _ci_find(rf, stripped), False
        if _ci_find(rf, col):
            return "right", _ci_find(rf, col), True
        return "left", col, True
    if stripped:
        return "right", stripped, True
    return "left", col, True


@analyzer("joiner")
def joiner_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    jt = cfg.get("join_type", "inner")
    side, name, assumed = _join_side(ix, node, col)
    if side not in ("left", "right") or not name:
        return Contribution("unresolved", unresolved=f"{col} is not an output column of this Joiner (it is not selected in its output columns, or it exists on neither input)")
    c = Contribution("joined", props={"join_type": jt, "side": side}, deps=[Dep(side, name)],
                     description=f"taken from the {side} input ({'detail' if side == 'left' else 'master'} side) of the join")
    if assumed:
        c.assumed = f"the column lists of the Joiner's inputs are not known, so {col} was assumed to come from the {side} input"
    parts, lf = [], ix.fields(node["id"], "left")
    if cfg.get("condition_mode", "simple") == "advanced" and cfg.get("condition"):
        prefix = cfg.get("right_prefix", "right_")
        rf = ix.fields(node["id"], "right")

        def scope(f):
            if lf is not None and _ci_find(lf, f):
                return "left", _ci_find(lf, f)
            if f.startswith(prefix) and (rf is None or _ci_find(rf, f[len(prefix):])) and lf is not None:
                return "right", f[len(prefix):]
            if rf is not None and _ci_find(rf, f):
                return "right", _ci_find(rf, f)
            return "left", f
        _text_deps(cfg["condition"], "left", "join", c, scope)
        parts.append(cfg["condition"])
    else:
        for cond in cfg.get("conditions") or []:
            if isinstance(cond, dict) and cond.get("left") and cond.get("right"):
                c.add(Dep("left", cond["left"], "join"))
                c.add(Dep("right", cond["right"], "join"))
                parts.append(f"left.{cond['left']} = right.{cond['right']}")
    c.props["conditions"] = parts
    return c


# ----------------------------------------------------------------------------------------------------------- Lookup
@analyzer("lookup")
def lookup_(ix, node, out_port, col):
    cfg = node.get("config") or {}
    returns = [r for r in (cfg.get("return_fields") or []) if isinstance(r, dict) and r.get("field") and r.get("include", True) is not False]   # M30: an excluded one is not an output
    hit = next((r for r in returns if (r.get("output") or r["field"]) == col), None)
    if hit is None:
        c = _passthrough(col, description="passed through unchanged")
    else:
        c = Contribution("lookup", expression=f"LOOKUP({hit['field']})", props={"lookup_column": hit["field"], "default": hit.get("default")},
                         deps=[Dep("lookup", hit["field"])], description=f"the lookup column {hit['field']} of the matching lookup row")
    parts = []
    conds = [x for x in (cfg.get("conditions") or []) if isinstance(x, dict)]
    for n, cond in enumerate(conds):
        op = " ".join(str(cond.get("operator", "=")).upper().split()) if str(cond.get("operator", "=")).strip()[:1].isalpha() else cond.get("operator", "=")
        if cond.get("input") and op in ("IS NULL", "IS NOT NULL"):               # M30: tests the incoming field only
            c.add(Dep("in", cond["input"], "lookup_condition"))
            text = f"{cond['input']} {op}"
        elif cond.get("input") and cond.get("lookup"):
            c.add(Dep("in", cond["input"], "lookup_condition"))
            c.add(Dep("lookup", cond["lookup"], "lookup_condition"))
            text = f"{cond['input']} {op} lookup.{cond['lookup']}"
        else:
            continue
        if n < len(conds) - 1 and str(cond.get("boolean") or "").upper() == "OR":
            text += " OR"                                                          # the next condition is joined by OR (AND is the default)
        parts.append(text)
    for adv in cfg.get("advanced_conditions") or []:
        if isinstance(adv, dict) and adv.get("expr"):
            _text_deps(adv["expr"], "in", "lookup_condition", c,
                       scope=lambda f: ("in", f[3:]) if f.startswith("IN_") else (("lookup", f[4:]) if f.startswith("LKP_") else ("in", f)))
            parts.append(adv["expr"])
    c.props.update(conditions=parts, multiple_match=cfg.get("multiple_match", "first"), no_match=cfg.get("no_match", "null"))
    return c

# ----------------------------------------------------------------------------------------------------------- SQL Transformation (M31)
@analyzer("sql_transform")
def sql_transform_(ix, node, out_port, col):
    """An output column of the user's SQL. References to the input table (config.input_table, default INPUT) are the incoming columns; the
    clauses that only decide which rows leave (WHERE, JOIN ... ON, GROUP BY, HAVING) are context dependencies. Columns of OTHER tables belong to
    the database, not to the mapping graph: they are listed and the column is reported as partial. A statement the parser cannot read gives
    an unresolved column; nothing is invented."""
    from . import sql_deps
    cfg = node.get("config") or {}
    sql = cfg.get("sql")
    table = str(cfg.get("input_table") or "INPUT")
    if not isinstance(sql, str) or not sql.strip():
        return Contribution("unresolved", unresolved="the SQL Transformation has no SQL, so its output columns cannot be explained")
    lin = sql_deps.column_lineage(sql.strip().rstrip(";"), col)
    if not lin.get("ok"):
        return Contribution("unresolved", unresolved=f"the SQL could not be parsed ({lin.get('error')}): the column cannot be traced")
    names = ix.fields(node["id"], "in")
    c = Contribution(lin.get("kind") if lin.get("kind") not in (None, "unknown") else "derived", expression=lin.get("expression"),
                     props={"sql_expression": lin.get("select_text"), "tables": [t.get("name") for t in lin.get("tables") or []],
                            "input_table": table, "execution_mode": cfg.get("execution_mode") or "database"})
    outside = []

    def take(pc, role):
        if str(pc["table"]).lower() == table.lower():
            hit = _ci_find(names, pc["column"])
            if names is not None and hit is None:
                c.notes.append(f"the SQL reads {table}.{pc['column']}, which the incoming rows do not have")
                return
            c.add(Dep("in", hit or pc["column"], role))
            if pc.get("assumed") and names is None:
                c.assumed = c.assumed or f"the incoming columns are not known, so {pc['column']} is assumed to come from {table}"
        else:
            outside.append(f"{pc['table']}.{pc['column']}")

    for pc in lin["columns"]:
        take(pc, VALUE)
    for clause in lin["context"]:
        role = {"join": "join", "where": "condition", "group_by": "group", "having": "condition"}.get(clause["clause"], "condition")
        for pc in clause["columns"]:
            take(pc, role)
    for prm in cfg.get("parameters") or []:        # a parameter bound to a MAPPING parameter is a dependency of the columns whose expression uses it
        if isinstance(prm, dict) and prm.get("mapping_parameter") and re.search(r":" + re.escape(str(prm.get("name"))) + r"\b", lin.get("expression") or ""):
            c.add(Dep("$", prm["mapping_parameter"], VALUE))
    if outside:
        c.props["database_columns"] = sorted(set(outside))
        c.assumed = f"{', '.join(sorted(set(outside))[:4])} are read from database table(s) by the SQL: lineage does not follow them into the database, so this column is not fully traced"
    if lin.get("unresolved"):
        c.notes.extend(lin["unresolved"])
        if not lin["columns"] and lin.get("kind") != "constant":
            return Contribution("unresolved", unresolved=lin["unresolved"][0])
        c.assumed = c.assumed or "; ".join(lin["unresolved"][:2])
    if not c.deps and not outside:
        c.origin = "constant" if lin.get("kind") == "constant" else "generated"
    c.description = f"SQL output column {col} of the SQL Transformation"
    return c



# ----------------------------------------------------------------------------------------------------------- Web Service (M33)
@analyzer("web_service")
def web_service_(ix, node, out_port, col):
    """M33: an incoming field kept by the node passes through. A value read from the service's answer is derived from the request, so it depends
    on every incoming field (and mapping parameter) that builds the request (address, headers, query, body). Nothing about the service is invented."""
    from ..ops_webservice import request_inputs
    cfg = node.get("config") or {}
    resp = cfg.get("response") if isinstance(cfg.get("response"), dict) else {}
    names = ix.fields(node["id"], "in")
    for column in resp.get("columns") or []:
        if isinstance(column, dict) and column.get("name") == col and column.get("include", True) is not False:
            fields, params = request_inputs(cfg)
            c = Contribution("derived", expression=f"{cfg.get('method', 'GET')} service answer → {column.get('path') or '$'}",
                             props={"method": cfg.get("method", "GET"), "json_path": column.get("path"), "records": resp.get("records") or "", "type": column.get("type", "auto")},
                             description=f"read from the service's JSON answer at {column.get('path') or '$'}; the request is built from {', '.join(sorted(fields)) or 'constants'}")
            for f in sorted(fields):
                hit = _ci_find(names, f) if names is not None else f
                c.add(Dep("in", hit or f, VALUE))
            for p in sorted(params):
                c.add(Dep("$", p, VALUE))
            if not fields and not params:
                c.origin = "generated"
            return c
    if col in (cfg.get("status_field"), cfg.get("error_field")):
        return Contribution("derived", expression="HTTP status of the service call" if col == cfg.get("status_field") else "error text of a failed call",
                            origin="generated", description="reported by the Web Service call")
    return _passthrough(col, description="passed through unchanged")


# ----------------------------------------------------------------------------------------------------------- everything else
def generic(ix, node, out_port, col):
    """A transformation type this version has no analyzer for (a custom or future one). Nothing is invented: when the column exists on the
    single input under the same name it is assumed to pass through, and the result is marked as an assumption (partially resolved)."""
    t = node.get("type")
    ports = IN_PORTS.get(t, ("in",))
    names = ix.fields(node["id"], ports[0])
    if len(ports) == 1 and ix.links(node["id"], ports[0]) and (names is None or _ci_find(names, col)):
        return Contribution("direct", deps=[Dep(ports[0], col)], assumed=f"there is no lineage analyzer for the transformation type '{t}': {col} is assumed to pass through unchanged")
    return Contribution("unresolved", unresolved=f"there is no lineage analyzer for the transformation type '{t}', so {col} cannot be explained")


def analyze_column(ix, node, out_port, col):
    fn = ANALYZERS.get(node.get("type"), generic)
    return fn(ix, node, out_port, col)


# ----------------------------------------------------------------------------------------------------------- node-level facts
def node_props(ix, node):
    """What the Configuration tab shows for a transformation, from its settings."""
    t, cfg = node.get("type"), node.get("config") or {}
    p = {}
    if t == "filter":
        p.update(condition=cfg.get("condition"), effect="Keeps only the rows for which the condition is true; it does not change any column's value")
    elif t == "transaction_control":
        p.update(expression=cfg.get("expression"), effect="Decides when the target database transaction is committed or rolled back; it does not change any column's value or any row")
    elif t == "expression":
        plist = cfg.get("ports") if isinstance(cfg.get("ports"), list) else None
        if plist is not None:
            p["ports"] = [{"name": x.get("name"), "input": bool(x.get("input")), "output": bool(x.get("output")), "variable": bool(x.get("variable")), "expression": x.get("expr"), "type": x.get("type")}
                          for x in plist if isinstance(x, dict)]
        else:
            p["ports"] = [{"name": x.get("name"), "output": True, "expression": x.get("expr"), "type": x.get("type")} for x in (cfg.get("outputs") or []) if isinstance(x, dict)]
    elif t == "joiner":
        p.update(join_type=cfg.get("join_type", "inner"), condition_mode=cfg.get("condition_mode", "simple"), left_role="Left input (detail, streamed)", right_role="Right input (master, held in memory)",
                 right_prefix=cfg.get("right_prefix", "right_"))
        p["conditions"] = [f"left.{c.get('left')} = right.{c.get('right')}" for c in (cfg.get("conditions") or []) if isinstance(c, dict)] if cfg.get("condition_mode", "simple") != "advanced" else [cfg.get("condition")]
    elif t == "aggregator":
        p.update(group_by=cfg.get("group_by") or [], aggregates=[f"{a.get('name')} = {str(a.get('function', '')).upper()}({a.get('field') or '*'})" for a in (cfg.get("aggregates") or []) if isinstance(a, dict)])
    elif t == "lookup":
        src = cfg.get("source") or {}
        p.update(source=ix.endpoint_summary(src), override=cfg.get("override"), multiple_match=cfg.get("multiple_match", "first"), no_match=cfg.get("no_match", "null"),
                 return_fields=[f"{r.get('field')} → {r.get('output') or r.get('field')}" for r in (cfg.get("return_fields") or []) if isinstance(r, dict) and r.get("include", True) is not False])
    elif t == "sql_transform":
        p.update(execution_mode=cfg.get("execution_mode") or "database", connection=cfg.get("connection"), input_table=cfg.get("input_table") or "INPUT",
                 input_mode=cfg.get("input_mode") or "auto", sql=cfg.get("sql"), parameters=[x.get("name") for x in (cfg.get("parameters") or []) if isinstance(x, dict)])
    elif t == "web_service":
        resp = cfg.get("response") if isinstance(cfg.get("response"), dict) else {}
        auth = cfg.get("auth") if isinstance(cfg.get("auth"), dict) else {}
        p.update(method=cfg.get("method", "GET"), url=cfg.get("url"), auth=auth.get("type", "none"), records=resp.get("records") or None, on_error=cfg.get("on_error", "reject"),
                 response_columns=[f"{x.get('name')} ← {x.get('path') or '$'}" for x in (resp.get("columns") or []) if isinstance(x, dict) and x.get("include", True) is not False])
    elif t == "router":
        p.update(mode=cfg.get("mode", "all_matches"), groups=[{"name": g.get("name"), "match": g.get("match", "all"), "conditions": [x.get("expr") for x in (g.get("conditions") or []) if isinstance(x, dict)]}
                                                               for g in (cfg.get("groups") or []) if isinstance(g, dict)])
    elif t == "masking":
        p.update(mode=cfg.get("mode", "random"), keep_original=bool(cfg.get("keep_original")), on_error=cfg.get("on_error", "reject"),
                 rules=[f"{r.get('column')} → {r.get('output') or r.get('column')}: {str(r.get('technique', '')).replace('_', ' ')}" for r in (cfg.get("rules") or []) if isinstance(r, dict) and r.get("enabled", True) is not False],
                 effect="Irreversibly masks the listed columns; it does not add or remove rows")
    elif t == "normalizer":
        p.update(multi_group=cfg.get("multi_group", "sequential"), null_handling=cfg.get("null_handling", "skip"), empty_handling=cfg.get("empty_handling", "skip"),
                 groups=[f"{g.get('name')}: " + ", ".join(x if isinstance(x, str) else str(x.get("column")) for x in (g.get("columns") or [])) + f" → {g.get('output') or g.get('name')}"
                         for g in (cfg.get("groups") or []) if isinstance(g, dict) and g.get("enabled", True) is not False],
                 effect="Turns repeating columns into rows: the number of rows changes")
    elif t == "stored_procedure":
        p.update(connection=cfg.get("connection"), routine=".".join(x for x in (cfg.get("schema"), cfg.get("procedure")) if x), routine_type=cfg.get("routine_type", "procedure"),
                 transaction=cfg.get("transaction", "commit_each_call"), on_error=cfg.get("on_error", "fail"),
                 effect="Calls a database stored procedure once per record and adds its OUT / INOUT / RETURN values and result-set columns")
    elif t == "sequence_generator":
        p.update(sequence_name=cfg.get("sequence_name"), start_value=cfg.get("start_value", 1), increment_by=cfg.get("increment_by", 1), end_value=cfg.get("end_value"),
                 cycle=bool(cfg.get("cycle")), data_type=str(cfg.get("data_type", "bigint")).upper(), scope=cfg.get("scope", "execution"),
                 effect="Adds a unique sequence number to every row; it does not add, remove or change rows")
    elif t == "sorter":
        p["sort_keys"] = [f"{k.get('field')} {str(k.get('order', 'asc')).upper()} (nulls {k.get('nulls', 'last')})" for k in (cfg.get("keys") or []) if isinstance(k, dict)]
    elif t == "union":
        p["inputs"] = len(ix.links(node["id"], "in"))
    elif t == "rank":
        p.update(partition_by=cfg.get("partition_by") or [], order_by=[k.get("field") for k in (cfg.get("order_by") or []) if isinstance(k, dict)],
                 function=cfg.get("function") or "rank", output=cfg.get("output") or "RANK", selection=cfg.get("selection") or "all")
    elif t == "window":
        p.update(partition_by=cfg.get("partition_by") or [], order_by=[k.get("field") for k in (cfg.get("order_by") or []) if isinstance(k, dict)],
                 functions=[f"{f.get('name')} = {str(f.get('function', '')).upper()}({f.get('field') or ''})" for f in (cfg.get("functions") or []) if isinstance(f, dict)])
    elif t in ("deduplicate", "remove_null_rows", "hash_key", "surrogate_key", "pivot", "unpivot", "flatten", "row_existence", "data_validation"):
        p.update({k: v for k, v in cfg.items() if k not in ("rules", "pivot_values", "columns") or t in ("remove_null_rows", "unpivot", "hash_key", "deduplicate")})
        if t == "data_validation":
            p["rules"] = [{"name": r.get("name"), "type": r.get("type"), "column": r.get("column")} for r in (cfg.get("rules") or []) if isinstance(r, dict)]
    elif t in TARGET_TYPES:
        op = cfg.get("operation") if isinstance(cfg.get("operation"), dict) else {}
        p.update(connection=cfg.get("connection"), object=cfg.get("object"), path=cfg.get("path"), strategy=cfg.get("strategy"), keys=cfg.get("keys") or [],
                 operation_mode=op.get("mode") if op and op.get("enabled", True) else None, delimiter=cfg.get("delimiter"))
        p = {k: v for k, v in p.items() if v not in (None, [], "")}
    elif t not in SOURCE_TYPES:
        p["note"] = f"No lineage analyzer exists for '{t}'"
    return {k: v for k, v in p.items() if v not in (None, "")}
