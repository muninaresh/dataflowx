"""Datatype tracking for validation (not used while rows are processed).

The engine's field propagation carries NAMES. This module carries a datatype per field next to it, only where the declared
or known type is certain; a field whose type cannot be known (for example the result of a SQL override) is simply missing
from the map and is never reported as a mismatch.

  CSV source        the declared schema; unlisted columns are text
  PostgreSQL table  the column types reported by the database
  Filter, Sorter, Remove Null Rows, Deduplicate, Data Validation, Row Existence (primary input)   unchanged; Union: the first input
  Hash Key, Surrogate Key                   unchanged, plus the new field
  Web Service (M33)                         incoming fields keep their type; response columns have their chosen type
  Sequence Generator (M37)                  incoming fields keep their type; NEXTVAL / CURRVAL are integer (SMALLINT / INTEGER / BIGINT) or decimal (DECIMAL)
  Normalizer (M36)                          kept fields keep their type; output fields have their group's datatype where it is known; occurrence integer, group / source fields string
  Masking (M35)                             untouched columns keep their type; a masked column has its rule's output datatype where it is known
  Rank (M32)                                unchanged, plus the rank field with its chosen datatype
  Joiner            as chosen in its output columns
  Aggregator        group-by keeps its type; count is integer; average is decimal (float for float); sum / min / max keep the field's type
  Expression        pass-through keeps the incoming type; a calculated output has its declared type
  Pivot, Unpivot    see the functions below
"""
from datetime import date, datetime
from decimal import Decimal

NUMERIC = ("integer", "decimal", "float")


def family(t):
    """Types that can be compared or joined with each other share a family (all numbers do; every other type stands alone)."""
    return "number" if t in NUMERIC else t


def compatible(a, b):
    return a is None or b is None or family(a) == family(b)


def _kept(names, types):
    return {n: types[n] for n in names if types.get(n)}


def out_types(op, names, up):
    """Types of the fields leaving `op`. `up`: types of the input ({name: type}), or {port: [types, ...]} for a multi-input node."""
    kind, c = op.kind, op.config or {}
    first = up if isinstance(up, dict) and not op.multi_input else {}
    if kind in ("mapplet_input", "mapplet_output"):   # M50: a port's declared datatype
        return {p["name"]: p.get("type", "string") for p in c.get("ports", [])}
    if kind == "csv_source":
        schema = c.get("schema") or {}
        return {n: schema.get(n, "string") for n in names}
    if kind == "pg_source":
        return _kept(names, getattr(op, "types", {}) or {})
    if kind in ("filter", "sorter", "remove_null_rows", "deduplicate", "data_validation", "transaction_control"):   # M34: Transaction Control adds and removes nothing
        return _kept(names, first)
    if kind == "masking":                             # M35: untouched columns keep their type; a masked column has the type its rule produces (when known)
        return _kept(names, getattr(op, "out_type_map", {}) or {})
    if kind == "normalizer":                          # M36: kept fields keep their type; each output field has its group's datatype (when known); the occurrence is an integer
        return _kept(names, getattr(op, "out_type_map", {}) or {})
    if kind == "stored_procedure":                    # M38: incoming fields keep their type; OUT / INOUT / RETURN fields and result columns have the parameter / column type
        return _kept(names, getattr(op, "out_type_map", {}) or {})
    if kind == "sequence_generator":                  # M37: incoming fields keep their type; NEXTVAL / CURRVAL have the sequence datatype (integer, or decimal)
        return _kept(names, getattr(op, "out_type_map", {}) or {})
    if kind == "row_existence":                       # only primary fields leave
        return _kept(names, ((up or {}).get("primary") or [{}])[0])
    if kind == "lookup":                              # M30: incoming fields keep their type; a return field has one only when it was given (see ops_lookup)
        out = _kept([n for n in names if n in first], first)
        out.update({n: t for n, t in (getattr(op, "return_types", {}) or {}).items() if t})
        return _kept(names, out)
    if kind == "sql_transform":                       # M31: only what the database / the saved output columns say; never guessed
        return _kept(names, getattr(op, "types", {}) or {})
    if kind == "web_service":                         # M33: kept incoming fields keep their type; answer columns have the type chosen for them ("auto" is not known)
        out = _kept([n for n in names if n in first], first)
        for col in c.get("response", {}).get("columns") or []:
            if isinstance(col, dict) and col.get("name") and col.get("include", True) is not False and col.get("type") in ("string", "integer", "decimal", "float", "boolean", "date", "timestamp"):
                out[col["name"]] = col["type"]
        if c.get("status_field"):
            out[c["status_field"]] = "integer"
        if c.get("error_field"):
            out[c["error_field"]] = "string"
        return _kept(names, out)
    if kind == "union":
        lists = (up or {}).get("in") or [{}]
        return _kept(names, lists[0])
    if kind == "rank":                                # M32: incoming fields keep their type; the rank field has the chosen one
        out = _kept(names, first)
        if c.get("output"):
            out[c["output"]] = c.get("type") if c.get("type") in ("integer", "decimal", "float", "string") else "integer"
        return _kept(names, out)
    if kind in ("hash_key", "surrogate_key"):
        out = _kept(names, first)
        if c.get("output"):
            out[c["output"]] = c.get("type") if c.get("type") in ("string", "integer") else ("string" if kind == "hash_key" else "integer")
        return out
    if kind == "joiner":
        return _kept(names, getattr(op, "out_type_map", {}) or {})
    if kind == "aggregator":
        out = _kept(c.get("group_by") or [], first)
        for a in c.get("aggregates") or []:
            if not isinstance(a, dict) or not a.get("name"):
                continue
            src, fn = first.get(a.get("field")), a.get("function")
            if fn in ("count", "count_all"):
                out[a["name"]] = "integer"
            elif fn == "avg":
                out[a["name"]] = "float" if src == "float" else "decimal"
            elif src:
                out[a["name"]] = src
        return _kept(names, out)
    if kind == "expression":
        out = {}
        if isinstance(c.get("ports"), list):
            for p in c["ports"]:
                if not isinstance(p, dict) or not p.get("name") or not p.get("output"):
                    continue
                t = first.get(p["name"]) if p.get("input") else p.get("type")
                if t:
                    out[p["name"]] = t
        else:
            out.update(first)
            for o in c.get("outputs") or []:
                if isinstance(o, dict) and o.get("name") and o.get("type"):
                    out[o["name"]] = o["type"]
        return _kept(names, out)
    if kind == "pivot":
        group = c.get("group_by") or []
        fn, vt = c.get("function") or "sum", first.get(c.get("value"))
        t = "integer" if fn in ("count", "count_all") else ("float" if vt == "float" else "decimal") if fn == "avg" else vt
        out = _kept(group, first)
        if t:
            out.update({n: t for n in names if n not in group})
        return _kept(names, out)
    if kind == "unpivot":
        moved = c.get("columns") or []
        kept = c.get("id_columns") or [n for n in first if n not in moved]
        out = _kept(kept, first)
        out[c.get("name_column") or "ATTRIBUTE"] = "string"
        kinds = {first[m] for m in moved if first.get(m)}
        vt = c.get("value_type") if c.get("value_type") not in (None, "auto") else (next(iter(kinds)) if len(kinds) == 1 else None)
        if vt:
            out[c.get("value_column") or "VALUE"] = vt
        return _kept(names, out)
    return {}


# ------------------------------------------------------------------ static check of a condition (Joiner, advanced)
def _value_family(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float, Decimal)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, datetime):
        return "timestamp"
    if isinstance(v, date):
        return "date"
    return None


def check_condition(ast, types, params):
    """Type problems of a condition (the parsed tree), without any data. Returns (messages, family of the result or None).
    Only what is certain is reported: a field or function result of unknown type is accepted."""
    msgs = []

    def say(text):
        if text not in msgs:
            msgs.append(text)

    def label(node, fam):
        if node[0] == "field":
            return f"{node[1]!r} ({types.get(node[1], fam)})"
        if node[0] == "lit":
            return f"the value {node[1]!r}"
        return f"a {fam} expression"

    def walk(node):
        kind = node[0]
        if kind == "lit":
            return _value_family(node[1])
        if kind == "field":
            t = types.get(node[1])
            return family(t) if t else None
        if kind == "param":
            return _value_family(params.get(node[1]))
        if kind == "isnull":
            walk(node[1])
            return "boolean"
        if kind == "call":
            for a in node[2]:
                walk(a)
            return None
        if kind == "un":
            f = walk(node[2])
            if node[1] == "NOT":
                if f not in (None, "boolean"):
                    say(f"data type mismatch: NOT needs a true/false condition but got {label(node[2], f)}")
                return "boolean"
            if f not in (None, "number"):
                say(f"data type mismatch: a minus sign needs a number but got {label(node[2], f)}")
            return "number"
        op, a, b = node[1], node[2], node[3]
        fa, fb = walk(a), walk(b)
        if op in ("AND", "OR"):
            for side, f in ((a, fa), (b, fb)):
                if f not in (None, "boolean"):
                    say(f"data type mismatch: {op} needs true/false conditions on both sides but got {label(side, f)}")
            return "boolean"
        if op in ("+", "-", "*", "/"):
            for side, f in ((a, fa), (b, fb)):
                if f not in (None, "number"):
                    say(f"data type mismatch: {op} needs numbers but got {label(side, f)}")
            return "number"
        if op == "||":
            return "string"
        if fa and fb and fa != fb:       # = <> < <= > >=
            say(f"data type mismatch: {label(a, fa)} is compared with {label(b, fb)}, which is a different type")
        return "boolean"

    result = walk(ast)
    if result not in (None, "boolean"):
        say(f"data type mismatch: the condition must give true or false, not a {result}")
    return msgs, result
