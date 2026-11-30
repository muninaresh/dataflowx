"""Flatten / Explode: turns a JSON field into columns (flatten) and its arrays into rows (explode).

The transformation reads ONE incoming field that holds JSON (text, or an object that is already parsed), for example a
CSV column or a PostgreSQL json / jsonb column, and produces tabular rows:

  * root      the object to read from ("" = the whole document, or a path such as "data.order")
  * columns   the output columns: a dotted path (relative to the root), a name, a datatype, and whether it is included.
              The columns are declared, not discovered while running, so the fields leaving the node are known before the
              mapping runs. The designer fills the list from a sample document (jsonx.designer_view, which uses jsonx.discover).
  * explode   the arrays that turn into rows: one output row per element, every other field repeated on each row.
              Columns whose path starts with the array's path read from the element ("items.product").
  * combine   needed when more than one array is exploded, so nothing is multiplied by accident:
                hierarchical  each array lies inside the previous one (items, then items.tags): sequential expansion
                cartesian     independent arrays, every combination (rows = product of the lengths)
                zip           independent arrays, matched by position, the shorter ones padded with NULL
              Nested arrays can also be handled by several Flatten nodes one after another.

Empty arrays, null / missing arrays and null elements, malformed JSON and unexpected structure all have a setting.
All JSON work (parsing, paths, datatype conversion, error classes, structure discovery) belongs to the jsonx framework; this
module only decides what to do with the rows. Paths use the framework's syntax: `customer.address.city` or `$.customer.address.city`,
`items[0].product`, and `$.items[*].product` for the elements of an exploded array (the [*] only says "each element").
A document that is itself an array is exploded with the path `$`.
One input record is expanded completely before any of its rows leave the node, so a record is never half written:
if it fails, none of its rows appear. The cap max_rows_per_record bounds the memory one record can use.
"""
import itertools
import re

from . import jsonx
from .ops import Batch, Op, SpecError

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COMBINE = ("hierarchical", "cartesian", "zip")
ON_EMPTY = ("drop", "keep")           # drop: the record produces no row; keep: one row with NULL element values
ON_ERROR = ("reject", "skip", "null")
NULL_ELEMENTS = ("keep", "skip")
CONFIG_VERSION = 1
DEFAULT_MAX_ROWS = 1_000_000
CHUNK_ROWS = 2000                     # output rows gathered before they are handed on (whole records only)
_PLACEHOLDER = (None, None)           # the element bound to an array that produced no element


def _steps(path):
    """(steps, None) for a usable path, or (None, reason). Wildcards are dropped: [*] only marks an array's elements."""
    try:
        compiled = jsonx.compile_path(path)
    except jsonx.JsonPathError as exc:
        return None, exc.message
    return tuple(st for st in compiled.steps if not isinstance(st, jsonx.Wildcard)), None


def _read(node, steps):
    """A value at definite steps; a missing field is None. Raises JsonStructureError."""
    value = jsonx.resolve_steps(node, steps)
    return None if value is jsonx.MISSING else value


def _whole(v, low, high=None):
    return not isinstance(v, bool) and isinstance(v, int) and v >= low and (high is None or v <= high)


class FlattenOp(Op):
    kind = "flatten"

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        if c.get("config_version", CONFIG_VERSION) != CONFIG_VERSION:
            msgs.append(f"config.config_version {c.get('config_version')!r} is not supported by this engine (it reads version {CONFIG_VERSION})")
        source = c.get("source")
        if not isinstance(source, str) or not source:
            msgs.append("config.source is required: the incoming field that holds the JSON")
        elif source not in in_fields:
            msgs.append(f"config.source {source!r} does not exist upstream")

        root = c.get("root", "")
        root_steps = ()
        if root not in ("", "$"):
            root_steps, problem = _steps(root)
            if problem:
                msgs.append(f"config.root {problem}")
        delimiter = c.get("delimiter", "_")
        if not isinstance(delimiter, str) or not 1 <= len(delimiter) <= 3 or delimiter != delimiter.strip():
            msgs.append("config.delimiter must be 1 to 3 characters without spaces, for example _ or .")
        prefix = c.get("prefix", "")
        if not isinstance(prefix, str):
            msgs.append("config.prefix must be text")

        for key, allowed, default in (("combine", COMBINE, None), ("on_error", ON_ERROR, "reject"), ("null_elements", NULL_ELEMENTS, "keep")):
            if c.get(key, default) is not None and c.get(key, default) not in allowed:
                msgs.append(f"config.{key} must be one of {allowed}")
        max_rows = c.get("max_rows_per_record", DEFAULT_MAX_ROWS)
        if not _whole(max_rows, 1):
            msgs.append("config.max_rows_per_record must be a whole number of at least 1")
            max_rows = DEFAULT_MAX_ROWS

        arrays = self._arrays(c.get("explode", []), msgs)
        combine = c.get("combine")
        if len(arrays) > 1:
            if combine not in COMBINE:
                msgs.append(f"{len(arrays)} arrays are exploded: config.combine must say how they are combined, one of {COMBINE} "
                            "(hierarchical: each array inside the previous; cartesian: every combination; zip: matched by position)")
            elif combine == "hierarchical":
                for prev, cur in zip(arrays, arrays[1:]):
                    if cur["segs"][:len(prev["segs"])] != prev["segs"] or len(cur["segs"]) == len(prev["segs"]):
                        msgs.append(f"hierarchical: {cur['path']!r} must lie inside the array before it ({prev['path']!r}); list outer arrays first, "
                                    "or use combine 'cartesian' or 'zip' for independent arrays")
            else:
                for a, b in itertools.permutations(arrays, 2):
                    if b["segs"][:len(a["segs"])] == a["segs"]:
                        msgs.append(f"{combine}: {b['path']!r} lies inside {a['path']!r}: use combine 'hierarchical' for nested arrays")
                        break
        columns = self._columns(c.get("columns"), delimiter if isinstance(delimiter, str) else "_", prefix if isinstance(prefix, str) else "", msgs)

        keep = c.get("keep_fields")
        if keep is None:
            kept = list(in_fields)
        elif isinstance(keep, list) and all(isinstance(x, str) for x in keep):
            kept = [f for f in keep if f in in_fields]
            msgs += [f"keep_fields lists {f!r}, which does not exist upstream" for f in dict.fromkeys(keep) if f not in in_fields]
            if len(set(keep)) != len(keep):
                msgs.append("keep_fields lists a field more than once")
        else:
            msgs.append("config.keep_fields must be a list of field names (leave it out to keep every incoming field)")
            kept = list(in_fields)

        generated = [col["name"] for col in columns if col["include"]] + [a["index_field"] for a in arrays if a["index_field"]]
        if not generated and not msgs:
            msgs.append("no output columns: add columns to flatten, or tick Include on at least one of them")
        seen, taken = set(), set(kept)
        for name in generated:
            if name in taken or name in seen:
                where = "an incoming field that is kept" if name in taken else "another output column"
                msgs.append(f"output column {name!r} has the same name as {where}: rename it, untick Include, or drop the incoming field from keep_fields")
            seen.add(name)
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in dict.fromkeys(msgs)])

        # ---- compiled form used while running
        self.source, self.root = source, root_steps or ()
        self.keep, self.arrays, self.combine = kept, arrays, (combine if len(arrays) > 1 else "hierarchical")
        self.on_error, self.null_elements, self.max_rows = c.get("on_error", "reject"), c.get("null_elements", "keep"), max_rows
        self.cols = []
        for col in columns:
            if not col["include"]:
                continue
            owner = None                                 # the exploded array this column reads from: the longest one that is a prefix of its path
            for a in arrays:
                if col["segs"][:len(a["segs"])] == a["segs"] and (owner is None or len(a["segs"]) > len(owner["segs"])):
                    owner = a
            self.cols.append((col["name"], col["type"], col["segs"], owner["segs"] if owner else None,
                              col["segs"][len(owner["segs"]):] if owner else col["segs"]))
        self.out_names = generated
        self.d = {"records_in": 0, "records_ok": 0, "rows_generated": 0, "records_without_rows": 0, "empty_arrays": 0, "null_arrays": 0,
                  "null_elements": 0, "malformed_records": 0, "structure_errors": 0, "values_set_to_null": 0, "largest_record_rows": 0}
        self.details = self.d
        return kept + generated

    # ------------------------------------------------------------------ configuration
    def _arrays(self, raw, msgs):
        if not isinstance(raw, list):
            msgs.append("config.explode must be a list of arrays: [{path, on_empty, on_null}]")
            return []
        out, seen = [], set()
        for i, a in enumerate(raw, 1):
            if not isinstance(a, dict):
                msgs.append(f"explode #{i} must be an object with a path")
                continue
            path = a.get("path")
            segs, problem = _steps(path)
            if problem:
                msgs.append(f"explode #{i} path {problem}")
                continue
            if segs in seen:
                msgs.append(f"array {path!r} is listed more than once")
                continue
            seen.add(segs)
            on_empty, on_null = a.get("on_empty", "drop"), a.get("on_null", a.get("on_empty", "drop"))
            for label, v in (("on_empty", on_empty), ("on_null", on_null)):
                if v not in ON_EMPTY:
                    msgs.append(f"array {path!r}: {label} must be 'drop' (no row for the record) or 'keep' (one row with NULL element values)")
            index_field = a.get("index_field")
            if index_field is not None and (not isinstance(index_field, str) or not _NAME.match(index_field)):
                msgs.append(f"array {path!r}: index_field must be a valid new field name (letters, digits and underscore)")
                index_field = None
            out.append({"path": path, "segs": segs, "on_empty": on_empty, "on_null": on_null, "index_field": index_field or None})
        return out

    def _columns(self, raw, delimiter, prefix, msgs):
        if not isinstance(raw, list) or not raw:
            msgs.append("config.columns must list the columns to produce: [{path, name, type}]")
            return []
        out = []
        for i, col in enumerate(raw, 1):
            if not isinstance(col, dict):
                msgs.append(f"column #{i} must be an object with a path")
                continue
            path = col.get("path")
            segs, problem = _steps(path if path != "" else "$")
            if problem:
                msgs.append(f"column #{i} path {problem}")
                continue
            name = col.get("name") or jsonx.column_name(segs, delimiter, prefix)
            if not name:
                msgs.append(f"column {path!r} needs a name")
                continue
            if not isinstance(name, str) or any(ch in name for ch in "\r\n\t\x00") or name != name.strip():
                msgs.append(f"column name {name!r} is not valid (no spaces at the ends, no line breaks or tabs)")
                continue
            typ = col.get("type", "auto")
            if typ not in jsonx.COLUMN_TYPES:
                msgs.append(f"column {name!r}: type {typ!r} is not one of {jsonx.COLUMN_TYPES}")
                continue
            if "include" in col and not isinstance(col["include"], bool):
                msgs.append(f"column {name!r}: include must be true or false")
            out.append({"path": path, "segs": segs, "name": name, "type": typ, "include": col.get("include", True) is not False})
        return out

    # ------------------------------------------------------------------ expanding one record
    def _elements(self, base, spec, rel):
        """The elements of one array as [(element, position)], or [] / [placeholder] when it has none. Returns (items, placeholder)."""
        value = _read(base, rel)
        if value is None:
            self.d["null_arrays"] += 1
            policy = spec["on_null"]
        elif not isinstance(value, list):
            raise jsonx.JsonStructureError(f"this is {'an' if isinstance(value, dict) else 'a'} {jsonx.kind_of(value)}, not an array: it cannot be exploded", path=jsonx.format_path(spec["segs"]))
        else:
            items = [(el, i) for i, el in enumerate(value)]
            if self.null_elements == "skip":
                kept = [it for it in items if it[0] is not None]
                self.d["null_elements"] += len(items) - len(kept)
                items = kept
            else:
                self.d["null_elements"] += sum(1 for it in items if it[0] is None)
            if items:
                return items, False
            if not value:
                self.d["empty_arrays"] += 1
            policy = spec["on_empty"]
        return ([_PLACEHOLDER], True) if policy == "keep" else ([], False)

    def _contexts(self, root):
        """Every combination of elements for this record, each as {array path segments: (element, position)}."""
        arrays, cap = self.arrays, self.max_rows
        if not arrays:
            yield {}
            return
        if self.combine == "hierarchical":
            made = 0
            # depth-first, in document order
            def descend(i, base, ctx):
                nonlocal made
                spec = arrays[i]
                rel = spec["segs"][len(arrays[i - 1]["segs"]):] if i else spec["segs"]
                items, placeholder = self._elements(base, spec, rel)
                if placeholder:
                    made += 1
                    if made > cap:
                        raise jsonx.JsonLimitError(f"one record produces more than {cap} rows (config.max_rows_per_record)")
                    yield {**ctx, **{a["segs"]: _PLACEHOLDER for a in arrays[i:]}}   # nothing below an empty array
                    return
                for item in items:
                    nxt = {**ctx, spec["segs"]: item}
                    if i + 1 < len(arrays):
                        yield from descend(i + 1, item[0], nxt)
                    else:
                        made += 1
                        if made > cap:
                            raise jsonx.JsonLimitError(f"one record produces more than {cap} rows (config.max_rows_per_record)")
                        yield nxt
            yield from descend(0, root, {})
            return
        parts = [self._elements(root, spec, spec["segs"]) for spec in arrays]
        if self.combine == "cartesian":
            size = 1
            for items, _ in parts:
                size *= len(items)
            if size > cap:
                raise jsonx.JsonLimitError(f"the arrays combine into {size} rows for one record, more than {cap} (config.max_rows_per_record)")
            for combo in itertools.product(*[items for items, _ in parts]):
                yield {a["segs"]: el for a, el in zip(arrays, combo)}
            return
        lists = [[] if placeholder else items for items, placeholder in parts]     # zip
        n = max(len(x) for x in lists)
        if n > cap:
            raise jsonx.JsonLimitError(f"one record produces {n} rows, more than {cap} (config.max_rows_per_record)")
        if n == 0:
            if all(placeholder for _, placeholder in parts):
                yield {a["segs"]: _PLACEHOLDER for a in arrays}
            return
        for k in range(n):
            yield {a["segs"]: (lst[k] if k < len(lst) else _PLACEHOLDER) for a, lst in zip(arrays, lists)}

    def _value(self, root, ctx, name, typ, segs, owner, rest):
        if owner is None:
            value = _read(root, rest)
        else:
            element = ctx[owner][0]
            value = _read(element, rest) if element is not None else None
        try:
            return jsonx.convert(value, typ)
        except jsonx.JsonTypeError as exc:
            if self.on_error == "null":
                self.d["values_set_to_null"] += 1
                return None
            raise exc.with_context(path=f"column {name}")

    def _record(self, row):
        """All output rows for one input record, or an exception."""
        base = {f: row[f] for f in self.keep}
        doc = jsonx.parse(row[self.source])
        root = _read(doc, self.root) if self.root else doc
        out = []
        for ctx in self._contexts(root):
            new = dict(base)
            for name, typ, segs, owner, rest in self.cols:
                new[name] = self._value(root, ctx, name, typ, segs, owner, rest)
            for a in self.arrays:
                if a["index_field"]:
                    new[a["index_field"]] = ctx[a["segs"]][1]
            out.append(new)
        return out

    def process_chunks(self, rows):
        """Yields Batches; the first one carries the whole input in the statistics. Whole records only: a record's rows are never split by a failure."""
        d, out, rejected, filtered, first = self.d, [], [], 0, True

        def emit():
            nonlocal out, rejected, filtered, first
            batch = Batch(out, rejected, filtered)
            out, rejected, filtered = [], [], 0
            return batch

        for row in rows:
            d["records_in"] += 1
            try:
                produced = self._record(row)
            except jsonx.JsonError as exc:                  # every JSON problem is one of the framework's errors
                if isinstance(exc, jsonx.JsonParseError):
                    d["malformed_records"] += 1
                elif isinstance(exc, jsonx.JsonStructureError):
                    d["structure_errors"] += 1
                limit = isinstance(exc, jsonx.JsonLimitError)
                if self.on_error == "skip" and not limit:
                    filtered += 1
                elif self.on_error == "null" and isinstance(exc, (jsonx.JsonParseError, jsonx.JsonStructureError)):
                    d["records_ok"] += 1
                    d["rows_generated"] += 1
                    out.append({**{f: row[f] for f in self.keep}, **{n: None for n in self.out_names}})
                else:
                    rejected.append(jsonx.to_reject(row, exc))
            else:
                d["records_ok"] += 1
                d["rows_generated"] += len(produced)
                d["largest_record_rows"] = max(d["largest_record_rows"], len(produced))
                if not produced:
                    d["records_without_rows"] += 1
                out.extend(produced)
            if len(out) >= CHUNK_ROWS:
                yield emit()
        yield emit()

    def process(self, rows):
        batch = Batch([], [], 0)
        for part in self.process_chunks(rows):
            batch.rows += part.rows
            batch.rejected += part.rejected
            batch.filtered += part.filtered
        return batch

    def balanced(self, st):
        d = self.d
        return st["rows_in"] == d["records_ok"] + st["rejected"] + st["filtered"] and st["rows_out"] == d["rows_generated"]


FLATTEN_OPS = {FlattenOp.kind: FlattenOp}
