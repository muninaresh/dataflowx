"""Test API and response schema discovery for the Web Service transformation's designer (M33).

`run_test(config, sample, ...)` sends ONE real request, built exactly as a run builds it for one row (the values of `sample` stand for an incoming
row), with no retries and no cache, and describes what happened: the request as it was sent (secrets hidden), the status, the response, and
(when the answer is JSON) the fields found in it. It changes nothing: the mapping is never modified here; the designer applies discovered fields
only after the user confirms.

A request that may change data (POST, PUT, PATCH, DELETE) is only sent when `confirm_unsafe` is true: the designer asks first.
The same address policy as a run applies (engine/ws_http.py): the test cannot reach metadata services or, unless the administrator allows it,
private addresses.
"""
import copy
import re
from datetime import datetime, timezone

from . import jsonx
from .ops import SpecError, cast_value
from .ops_webservice import WebServiceOp
from .ws_http import METHODS

_PROBE = {"name": "WS_PROBE", "path": "$", "type": "string"}
_SAFE = ("GET",)
MAX_FIELDS = 500


def _walk(doc, steps):
    """The first value found along the steps (an array contributes its first non-null element), or None."""
    nodes = [doc]
    for st in steps:
        nxt = []
        for n in nodes:
            if isinstance(n, list):
                n = next((x for x in n if x is not None), None)
            if isinstance(n, dict) and isinstance(st, jsonx.Key) and st.name in n:
                nxt.append(n[st.name])
        nodes = nxt
        if not nodes:
            return None
    n = nodes[0]
    return n


def _name_for(steps):
    base = next((s.name for s in reversed(steps) if isinstance(s, jsonx.Key)), "value")
    name = re.sub(r"[^A-Za-z0-9_]", "_", base)
    return name if re.match(r"[A-Za-z_]", name) else "_" + name


def discover(doc):
    """Fields of a JSON answer, ready for the designer: {tree, fields, arrays, root_is_array, suggested_records}.
    A field inside an array carries that array's path (`array`) and its path relative to the array's elements (`relative`)."""
    if not isinstance(doc, (dict, list)):
        return {"tree": None, "fields": [], "arrays": [], "root_is_array": False, "suggested_records": ""}
    structure = jsonx.discover([doc])
    view = jsonx.designer_view([doc])
    arrays = [{"path": a.path, "steps": a.steps, "element": "object" if a.element is not None and a.element.kind == "object" else "value"} for a in structure.arrays()]
    fields = []
    for f, depth in structure.walk():
        if depth == 0 or f.kind == "object" and f.children:
            continue
        if f.kind == "array" and f.element is not None and f.element.kind == "object":
            continue                                    # a repeating group: chosen as Records, not as a column
        inside = [a for a in arrays if len(f.steps) > len(a["steps"]) and f.steps[:len(a["steps"])] == a["steps"] and a["path"] != f.path]
        arr = max(inside, key=lambda a: len(a["steps"]))["path"] if inside else None
        rel = ".".join(s.name for s in f.steps[len(next(a for a in arrays if a["path"] == arr)["steps"]):] if isinstance(s, jsonx.Key)) if arr else None
        v = _walk(doc, f.steps)
        sample = None if v is None else (jsonx.to_json_text(v) if isinstance(v, (dict, list)) else jsonx.scalar_text(v))
        absolute = f.path if f.path.startswith("$") else f.path
        fields.append({"path": absolute, "relative": rel, "array": arr, "name": _name_for(f.steps), "type": f.type if f.kind != "array" else "string",
                       "kind": f.kind, "nullable": f.nullable, "sample": (sample[:120] if sample else sample)})
        if len(fields) >= MAX_FIELDS:
            break
    object_arrays = [a["path"] for a in arrays if a["element"] == "object"]
    root_array = isinstance(doc, list)
    suggested = "$" if root_array else (object_arrays[0] if len(object_arrays) == 1 else "")
    for a in arrays:
        a.pop("steps")
    return {"tree": view["tree"], "fields": fields, "arrays": arrays, "root_is_array": root_array, "suggested_records": suggested}


def run_test(config, sample=None, params=None, field_types=None, confirm_unsafe=False, policy=None, declared_params=None):
    """See the module description. Returns plain data; never raises for a problem with the request or the service."""
    result = {"ok": False, "needs_confirmation": False, "validation_errors": [], "request": None, "response": None, "error": None, "discovery": None}
    if not isinstance(config, dict):
        result["validation_errors"] = ["the configuration is not valid"]
        return result
    cfg = copy.deepcopy(config)
    method = cfg.get("method", "GET")
    if method not in METHODS:
        result["validation_errors"] = [f"the HTTP method must be one of {METHODS}"]
        return result
    cfg["response"] = {"columns": [dict(_PROBE)], "accept_status": (cfg.get("response") or {}).get("accept_status") or [], "records": ""}   # only the request is tested
    for k in ("keep_fields", "status_field", "error_field", "retry", "concurrency", "requests_per_second", "cache_identical_requests", "on_error"):
        cfg.pop(k, None)
    sample = dict(sample or {})
    types = field_types or {}
    row = {}
    for name, raw in sample.items():
        if raw is None or raw == "":
            row[name] = None
            continue
        try:
            row[name] = cast_value(str(raw), types.get(name) or "string")
        except ValueError as exc:
            result["validation_errors"].append(f"the test value of {name}: {exc}")
    started = datetime.now(timezone.utc).replace(tzinfo=None)
    values = {k: str(v) for k, v in (params or {}).items()}
    values.update(RUN_START=started, RUN_DATE=started.date())
    for name in declared_params or []:
        values.setdefault(name, "")
    if result["validation_errors"]:
        return result
    ctx = {"params": values, "preview": False, "limit_rows": 1}
    if policy is not None:
        ctx["ws_policy"] = policy
    op = WebServiceOp("test", cfg, ctx)
    try:
        op.out_fields(list(row))
    except SpecError as exc:
        result["validation_errors"] = [re.sub(r"^\[test\]\s*", "", m) for m in exc.messages]
        return result
    if method not in _SAFE and not confirm_unsafe:
        result["needs_confirmation"] = True
        result["error"] = {"code": "WS_CONFIRM", "message": f"A {method} request may change data at the service. Confirm to send it."}
        return result
    info = op.test_call(row)
    doc = info.pop("doc", None)
    result.update(ok=info["ok"], request=info["request"], response=info["response"], error=info["error"])
    if info.get("elapsed_ms") is not None:
        result["elapsed_ms"] = info["elapsed_ms"]
    if doc is not None:
        result["discovery"] = discover(doc)
    return result
