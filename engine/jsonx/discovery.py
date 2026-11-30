"""JSON structure discovery: what does this JSON look like?

`discover(samples)` reads sample documents (JSON text, or parsed values) and returns a Structure: a tree of Field objects
with hierarchical paths, JSON kinds, engine datatypes (see types.py: promotion rules, nullable, conflict) and, for arrays,
the structure of their elements. Several samples are merged into one structure.

Example (the documented one):
    order_id            integer           $.order_id
    customer            object            $.customer
      customer.name     string
      customer.address  object
        customer.address.city  string
    items               array             $.items
      items.product     string            (an array's element fields are addressed through the array's path)
      items.quantity    integer

The Structure is plain metadata: `outline()` is the flat, indented list a designer shows, `to_dict()` is JSON-serialisable
and versioned (`schema_version`) so it can be stored, compared or evolved later, `columns()` is the flattened tabular view
(what Flatten / Explode offers as output columns). Nothing here depends on a transformation or on the UI.

Bounds: max_depth (containers deeper than this are kept as opaque JSON text), max_items (array elements read per array per
document), max_fields (fields in the result; JsonLimitError beyond it).
"""
from collections import OrderedDict
from dataclasses import dataclass, field

from .errors import JsonError, JsonLimitError
from .parser import parse
from .path import Key, Match, compile_path, element_steps, format_path, resolve_steps, MISSING
from .types import KINDS, TypeInferer, kind_of

SCHEMA_VERSION = 1
_SCALARS = ("boolean", "integer", "decimal", "string")


@dataclass
class Field:
    name: str
    steps: tuple
    path: str                  # canonical path: customer.address.city (with a leading $ when the document is an array)
    kind: str                  # object, array, boolean, integer, decimal, string, null (only null seen), mixed (conflict)
    type: str                  # the engine datatype to use for it
    nullable: bool
    conflict: bool = False
    count: int = 0             # how many times a value was seen
    opaque: bool = False       # a container below max_depth: not explored
    truncated: bool = False    # more array elements existed than max_items
    children: list = field(default_factory=list)
    element: "Field" = None    # arrays: the merged structure of the elements (same path as the array)

    @property
    def jsonpath(self):
        return format_path(self.steps)

    def to_dict(self):
        d = {"name": self.name, "path": self.path, "jsonpath": self.jsonpath, "kind": self.kind, "type": self.type,
             "nullable": self.nullable, "conflict": self.conflict, "count": self.count}
        if self.opaque:
            d["opaque"] = True
        if self.truncated:
            d["truncated"] = True
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        if self.element is not None:
            d["element"] = self.element.to_dict()
        return d


@dataclass
class Structure:
    root: Field
    documents: int = 0
    errors: list = field(default_factory=list)       # samples that could not be read (messages carry no data values)
    on_array_root: bool = False
    root_path: str = "$"       # the part of the documents that was described; every path in the Structure is relative to it

    def walk(self):
        """(Field, depth) for every field, parents before children; an array's element fields follow the array."""
        stack = [(self.root, 0)]
        while stack:
            f, d = stack.pop()
            yield f, d
            kids = list(f.children) if f.children else list(f.element.children) if f.element is not None and f.element.children else []
            stack.extend((c, d + 1) for c in reversed(kids))

    def find(self, path):
        """The Field at a path (any accepted spelling: items.product, $.items.product, $.items[*].product), or None."""
        want = element_steps(path)
        return next((f for f, _ in self.walk() if f.steps == want), None)

    def outline(self):
        """Flat rows for display: {path, depth, kind, type, nullable, conflict}; the root itself is not listed."""
        return [{"path": f.path, "depth": d, "kind": f.kind, "type": f.type, "nullable": f.nullable, "conflict": f.conflict}
                for f, d in self.walk() if d > 0 or self.on_array_root]

    def arrays(self):
        return [f for f, _ in self.walk() if f.kind == "array"]

    def to_dict(self):
        return {"schema_version": SCHEMA_VERSION, "documents": self.documents, "root": self.root.to_dict()}

    def columns(self, explode=(), delimiter="_", prefix="", max_depth=8, max_columns=500):
        return flat_columns(self, explode, delimiter, prefix, max_depth, max_columns)


# ----------------------------------------------------------------------------- reading the samples
class _Acc:
    __slots__ = ("kinds", "children", "element", "count", "objects", "opaque", "truncated")

    def __init__(self):
        self.kinds, self.children, self.element = set(), OrderedDict(), None
        self.count = self.objects = 0
        self.opaque = self.truncated = False


def _merge(acc, value, depth, max_depth, max_items):
    acc.count += 1
    kind = kind_of(value)
    acc.kinds.add(kind)
    if kind == "object":
        if depth >= max_depth:
            acc.opaque = True
            return
        acc.objects += 1
        for k, v in value.items():
            _merge(acc.children.setdefault(k, _Acc()), v, depth + 1, max_depth, max_items)
    elif kind == "array":
        if depth >= max_depth:
            acc.opaque = True
            return
        if acc.element is None:
            acc.element = _Acc()
        if len(value) > max_items:
            acc.truncated = True
        for item in value[:max_items]:
            _merge(acc.element, item, depth + 1, max_depth, max_items)


def _build(acc, name, steps, dollar, parent_objects, on_conflict, budget, in_element=False):
    budget[0] -= 1
    if budget[0] < 0:
        raise JsonLimitError("the structure has more fields than max_fields")
    path = format_path(steps, dollar=dollar)
    inferer = TypeInferer(on_conflict)
    for k in acc.kinds:
        inferer.observe_kind(k)
    res = inferer.result(path)
    nullable = res.nullable or (parent_objects is not None and acc.count < parent_objects)
    f = Field(name, steps, path, res.kind, res.type, nullable, res.conflict, acc.count, acc.opaque, acc.truncated)
    if res.kind == "object" and not acc.opaque:
        f.children = [_build(c, k, steps + (Key(k),), dollar, acc.objects, on_conflict, budget) for k, c in acc.children.items()]
    elif res.kind == "array" and not acc.opaque and acc.element is not None:
        f.element = _build(acc.element, "[]", steps, dollar, None, on_conflict, budget)
    return f


def discover(samples, root="$", *, max_depth=32, max_items=1000, max_fields=5000, on_conflict="string", duplicate_keys="last"):
    """Analyse sample documents and return a Structure. `root` is a path to the part to describe (default: the whole document); all paths in the result are relative to it.
    A sample that cannot be read is recorded in Structure.errors and skipped; an invalid root path raises JsonPathError."""
    steps = element_steps(root) if str(root).strip() not in ("", "$") else ()
    top, used, errors = _Acc(), 0, []
    for i, sample in enumerate(samples or [], 1):
        try:
            doc = parse(sample, duplicate_keys=duplicate_keys)
            if doc is None:
                continue
            at = resolve_steps(doc, steps)
            if at is MISSING:
                at = None
            _merge(top, at, 0, max_depth, max_items)
            used += 1
        except JsonError as exc:
            errors.append(str(exc.with_context(record=f"sample {i}")))
    if not used and not errors:
        errors.append("no sample document to read")
    is_array = "array" in top.kinds and "object" not in top.kinds
    f = _build(top, "$", (), is_array, None, on_conflict, [max_fields])      # paths are relative to `root`
    return Structure(f, used, errors, is_array, format_path(steps))


# ----------------------------------------------------------------------------- the flattened (tabular) view
def _unique(name, taken):
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def column_name(steps, delimiter="_", prefix=""):
    parts = [prefix] if prefix else []
    parts += [s.name if isinstance(s, Key) else str(s.n) for s in steps if isinstance(s, Key) or hasattr(s, "n")]
    return delimiter.join(parts)


def flat_columns(structure, explode=(), delimiter="_", prefix="", max_depth=8, max_columns=500):
    """What a tabular flattening of the structure would produce: {"columns": [{path, name, type, nullable}], "arrays": [...]}.
    Nested objects become columns (names joined by the delimiter). An array becomes columns only when it is listed in
    `explode` (its element fields, or the element itself for plain values); otherwise it is only reported in "arrays"."""
    wanted = {element_steps(p) for p in explode}
    columns, arrays, taken = [], [], set()

    def column(f, typ):
        if len(columns) >= max_columns:
            raise JsonLimitError(f"more than {max_columns} columns: describe a smaller part of the document or use fewer levels")
        name = _unique(column_name(f.steps, delimiter, prefix) or "value", taken)
        taken.add(name)
        columns.append({"path": f.path, "name": name, "type": typ, "nullable": f.nullable})

    def walk(f, depth):
        if f.kind == "object" and f.children and depth < max_depth:
            for c in f.children:
                walk(c, depth + 1)
        elif f.kind == "array":
            el = f.element
            ekind = "unknown" if el is None else "object" if el.kind == "object" else "array" if el.kind == "array" else "mixed" if el.kind == "mixed" else "primitive"
            on = f.steps in wanted
            arrays.append({"path": f.path, "element": ekind, "exploded": on, "nullable": f.nullable,
                           "fields": [c.name for c in el.children] if el is not None and el.kind == "object" else []})
            if on and el is not None:
                if el.kind == "object" and el.children and depth < max_depth:
                    for c in el.children:
                        walk(c, depth + 1)
                elif ekind in ("object", "array", "mixed"):
                    column(f, "string")             # nested arrays of arrays, mixed elements: kept as JSON text
                else:
                    column(f, el.type)
        elif f.kind in ("object", "mixed"):
            column(f, "string")                     # too deep to flatten further (or an empty object): JSON text
        else:
            column(f, f.type)

    root = structure.root
    if root.kind == "array":
        walk(root, 0)
    else:
        for c in root.children:
            walk(c, 1)
    return {"columns": columns, "arrays": arrays}


def _tree(f):
    kind = f.kind if f.kind in ("object", "array", "mixed", "null") else "scalar"
    out = {"name": f.name, "path": f.path, "kind": kind, "type": f.type, "nullable": f.nullable, "conflict": f.conflict}
    if kind == "object":
        out["children"] = [_tree(c) for c in f.children]
    elif kind == "array" and f.element is not None:
        out["element"] = _tree(f.element)
    return out


def designer_view(samples, root="$", delimiter="_", prefix="", explode=(), max_depth=8, **options):
    """Everything a designer form needs in one JSON-friendly dict: {tree, columns, arrays, errors, documents}."""
    s = discover(samples, root, **options)
    flat = s.columns(explode, delimiter, prefix, max_depth)
    return {"tree": _tree(s.root), "columns": flat["columns"], "arrays": flat["arrays"], "errors": s.errors, "documents": s.documents}
