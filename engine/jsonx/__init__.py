"""jsonx: the DataFlowX JSON processing framework.

Independent modules with one job each; transformations, connectors and the designer's back end consume them, none of them
knows about a transformation or the UI:

    errors      JsonError and its subclasses (stable codes, context, no data values in messages); to_reject() for the runner
    types       JSON kinds, type inference and promotion, conversion to engine datatypes
    parser      JSON text -> Python (standard library json; valid vs malformed)
    path        JSON path (a JSONPath subset): get / select / exists, compile_path
    discovery   structure discovery: Structure / Field metadata, the flattened tabular view, a designer-ready view

Typical use:
    from engine import jsonx
    doc = jsonx.parse(text)                                  # raises jsonx.JsonParseError
    jsonx.get(doc, "$.customer.id")                          # Match(value=101, type="integer", found=True, path="$.customer.id")
    jsonx.select(doc, "$.items[*].product")                  # [Match(...), ...]
    s = jsonx.discover([text1, text2]); s.outline(); s.to_dict()
"""
from .discovery import SCHEMA_VERSION, Field, Structure, column_name, designer_view, discover, flat_columns
from .errors import (JsonError, JsonLimitError, JsonParseError, JsonPathError, JsonStructureError, JsonTypeError, SchemaConflictError, to_reject)
from .parser import is_valid, parse
from .path import MISSING, Index, JsonPath, Key, Match, Wildcard, compile_path, element_steps, exists, format_path, get, resolve_steps, select
from .types import (COLUMN_TYPES, ENGINE_TYPES, KINDS, InferredType, TypeInferer, convert, engine_type, infer_values, kind_of, promote,
                    scalar_text, to_json_text)
