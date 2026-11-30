"""JSON type inference and value conversion, tied to the DataFlowX datatype system.

JSON kinds:   null, boolean, integer, decimal, string, object, array
Engine types: the engine's own TYPES (string, integer, decimal, float, boolean, date, timestamp)

Mapping from a JSON kind to the engine type that holds it:
    integer -> integer, decimal -> decimal, boolean -> boolean, string -> string,
    object and array -> string (kept as JSON text), null alone -> string (nothing is known: the field is "nullable")

Promotion (several values of one field, or the same field in several records) is explicit, never silent:
    integer + decimal           -> decimal                       widening: no value changes meaning
    any kind + null             -> that kind, nullable = True
    anything else (for example string + integer, boolean + integer, object + array)
                                -> a CONFLICT: with policy "string" (default) the field becomes string and is flagged `conflict`;
                                   with policy "error" SchemaConflictError is raised.
This module is the one place in the framework that uses the engine (for TYPES and cast_value); nothing else in jsonx does.
"""
import json
from dataclasses import dataclass
from decimal import Decimal

from ..ops import TYPES, cast_value
from .errors import JsonTypeError, SchemaConflictError

KINDS = ("null", "boolean", "integer", "decimal", "string", "object", "array")
ENGINE_TYPES = TYPES
COLUMN_TYPES = ("auto",) + TYPES          # "auto": keep the JSON value's own type
ON_CONFLICT = ("string", "error")
_TO_ENGINE = {"integer": "integer", "decimal": "decimal", "boolean": "boolean", "string": "string", "object": "string", "array": "string", "null": "string"}


def kind_of(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, (float, Decimal)):
        return "decimal"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return "string"


def engine_type(kind):
    return _TO_ENGINE[kind]


def promote(kinds):
    """The one kind that covers all the given kinds (null ignored), or None when they conflict. An empty set gives 'null'."""
    kinds = set(kinds) - {"null"}
    if not kinds:
        return "null"
    if len(kinds) == 1:
        return next(iter(kinds))
    if kinds == {"integer", "decimal"}:
        return "decimal"
    return None


@dataclass(frozen=True)
class InferredType:
    kind: str            # the JSON kind that covers every value seen ("mixed" on conflict)
    type: str            # the engine datatype to use
    nullable: bool
    conflict: bool = False
    kinds: tuple = ()    # every kind seen, in KINDS order


class TypeInferer:
    """Collects the kinds of the values of ONE field and answers with an InferredType. observe() takes any number of values."""

    def __init__(self, on_conflict="string"):
        if on_conflict not in ON_CONFLICT:
            raise ValueError(f"on_conflict must be one of {ON_CONFLICT}")
        self.on_conflict, self.kinds = on_conflict, set()

    def observe(self, value):
        self.kinds.add(kind_of(value))

    def observe_kind(self, kind):
        self.kinds.add(kind)

    def result(self, path=None):
        seen = tuple(k for k in KINDS if k in self.kinds)
        nullable = "null" in self.kinds
        covering = promote(self.kinds)
        if covering is None:
            if self.on_conflict == "error":
                raise SchemaConflictError("values of this field have incompatible kinds: " + ", ".join(k for k in seen if k != "null"), path=path)
            return InferredType("mixed", "string", nullable, True, seen)
        return InferredType(covering, engine_type(covering), nullable, False, seen)


def infer_values(values, on_conflict="string", path=None):
    inferer = TypeInferer(on_conflict)
    for v in values:
        inferer.observe(v)
    return inferer.result(path)


def to_json_text(value):
    """A value as compact JSON text. Decimal numbers stay numbers."""
    return json.dumps(value, default=_plain, ensure_ascii=False, separators=(",", ":"))


def _plain(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def scalar_text(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return format(v, "f")
    return str(v)


def convert(value, typ, path=None):
    """A parsed JSON value as an engine datatype. 'auto' (or None) keeps the JSON type; an object or array becomes JSON text.
    Raises JsonTypeError. The message names the kind and the target type, never the value."""
    if value is None:
        return None
    container = isinstance(value, (dict, list))
    if typ in (None, "auto"):
        return to_json_text(value) if container else value
    if typ == "string":
        return to_json_text(value) if container else scalar_text(value)
    kind = kind_of(value)
    if container:
        raise JsonTypeError(f"an {kind} cannot be converted to {typ}; use 'string' to keep it as JSON text", path=path)
    try:
        if typ == "integer":
            if kind == "boolean":
                raise ValueError
            if kind == "integer":
                return value
            if kind == "decimal":
                if Decimal(value) != Decimal(value).to_integral_value():
                    raise ValueError
                return int(value)
        elif typ == "decimal":
            if kind == "boolean":
                raise ValueError
            if isinstance(value, Decimal):
                return value
            if kind == "integer":
                return Decimal(value)
            if isinstance(value, float):
                return Decimal(repr(value))
        elif typ == "float":
            if kind == "boolean":
                raise ValueError
            if kind in ("integer", "decimal"):
                return float(value)
        elif typ == "boolean":
            if kind == "boolean":
                return value
            if kind != "string":                        # a number is not silently read as true / false; text such as "yes" follows the engine's rule
                raise ValueError
        elif typ not in ENGINE_TYPES:
            raise JsonTypeError(f"unknown datatype {typ!r}", path=path)
        return cast_value(scalar_text(value), typ)
    except (ValueError, ArithmeticError):
        raise JsonTypeError(f"a {kind} value cannot be converted to {typ}", path=path) from None
