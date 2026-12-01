"""Validation as the designer and the API use it: one function, no web or database imports (so it can be tested anywhere).

Returns {"valid", "errors", "fields", "port_fields", "meta"}:
  fields       node id -> the field names leaving the node (None where they cannot be worked out yet)
  port_fields  "node.port" -> field names of an output port whose columns differ from the node's own (Data Validation's "invalid")
  meta         node id -> extra facts the designer offers in its pickers, for example the columns of a Lookup source
"""
from .ops import SpecError
from .spec import build_plan


def _port_fields(port_fields) -> dict:
    return {f"{node}.{port}": names for (node, port), names in (port_fields or {}).items()}


def analyze_spec(spec, data_root, connections=None, params=None):
    try:
        plan = build_plan(spec, data_root, params, connections)
    except SpecError as exc:
        return {"valid": False, "errors": exc.messages, "fields": getattr(exc, "fields", {}),
                "port_fields": _port_fields(getattr(exc, "port_fields", {})), "meta": getattr(exc, "meta", {})}
    return {"valid": True, "errors": [], "fields": plan.fields, "port_fields": _port_fields(plan.port_fields), "meta": plan.meta}
