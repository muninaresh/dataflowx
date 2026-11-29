"""Pivot and Unpivot: turn rows into columns, and columns into rows.

Pivot     (blocking) one output row per group; one output column per configured pivot value. The output columns are
          fixed by the configuration, so the schema is known before any data is read (the designer and the downstream
          nodes see the columns at once). It reuses the Aggregator's calculations (sum, count, min, max, avg) and adds
          first, last and single (a value that must not repeat).
Unpivot   (streaming) every selected column becomes one output row: the identifier fields, a name field holding the
          column's name (or your label for it) and a value field. No buffering: memory use does not grow with the data.
"""
import re

from . import expression as ex
from . import hashing
from .ops import TYPES, Batch, Op, SpecError, _coerce
from .ops_multi import _FUNCS, _final, _initial, _limit, _step
from .ops import ResourceLimit

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_PIVOT_COLUMNS = 1000
PIVOT_FUNCS = _FUNCS + ("first", "last", "single")
_UNSET = object()          # a pivot cell that no row has reached (different from a cell whose values were all NULL)


class _Duplicate(Exception):
    """A second value arrived for a cell that must hold only one (function 'single')."""


def _is_name(n):
    return isinstance(n, str) and bool(_NAME.match(n))


def _list_of_names(label, value, in_fields, msgs, required=False, allow_missing_field=False):
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        msgs.append(f"config.{label} must be a list of field names")
        return []
    if required and not value:
        msgs.append(f"config.{label} needs at least one field")
    msgs += [f"{label} field {x!r} does not exist upstream" for x in value if x not in in_fields]
    dup = sorted({x for x in value if value.count(x) > 1})
    if dup:
        msgs.append(f"{label} lists {', '.join(map(repr, dup))} more than once")
    return list(value)


def _derived_column(text):
    """A column name for a pivot value that was given no name: letters, digits and underscore; V_ in front when it would start with a digit."""
    name = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")
    if not name:
        return None
    return "V_" + name if name[0].isdigit() else name


# ----------------------------------------------------------------------------- Pivot
class PivotOp(Op):
    kind = "pivot"
    shape = "blocking"

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        group_by = _list_of_names("group_by", c.get("group_by"), in_fields, msgs)
        key, value = c.get("pivot_key"), c.get("value")
        if not isinstance(key, str) or not key:
            msgs.append("config.pivot_key must name the field whose values become columns")
        elif key not in in_fields:
            msgs.append(f"pivot_key field {key!r} does not exist upstream")
        elif key in group_by:
            msgs.append(f"pivot_key {key!r} is also in group_by: a field cannot be both")
        fn = c.get("function", "sum")
        if fn not in PIVOT_FUNCS:
            msgs.append(f"config.function must be one of {PIVOT_FUNCS}")
        elif fn != "count_all":
            if not isinstance(value, str) or not value:
                msgs.append("config.value must name the field to calculate (only 'count_all' needs none)")
            elif value not in in_fields:
                msgs.append(f"value field {value!r} does not exist upstream")
        for flag in ("case_sensitive", "trim"):
            if flag in c and not isinstance(c[flag], bool):
                msgs.append(f"config.{flag} must be true or false")
        case_sensitive, trim = c.get("case_sensitive", True) is not False, c.get("trim", False) is True
        unexpected, missing = c.get("unexpected", "reject"), c.get("missing", "null")
        if unexpected not in ("reject", "ignore", "other"):
            msgs.append("config.unexpected must be 'reject' (reject the row), 'ignore' (drop and count it) or 'other' (add it to the other_column)")
        if missing not in ("null", "zero"):
            msgs.append("config.missing must be 'null' or 'zero'")
        elif missing == "zero" and fn not in ("sum", "count", "count_all"):
            msgs.append("config.missing 'zero' only works with the functions sum, count and count_all")

        used = set(group_by)
        columns, lookup = [], {}
        pv = c.get("pivot_values")
        if not isinstance(pv, list) or not pv:
            msgs.append("config.pivot_values must list the values to turn into columns (at least one): the columns of the result are fixed by this list")
            pv = []
        elif len(pv) > MAX_PIVOT_COLUMNS:
            msgs.append(f"config.pivot_values has {len(pv)} entries; the limit is {MAX_PIVOT_COLUMNS} columns")
            pv = []
        for i, item in enumerate(pv, start=1):
            if not isinstance(item, dict) or "value" not in item:
                msgs.append(f"pivot value {i} must be an object like {{\"value\": \"North\", \"column\": \"NORTH_SALES\"}}")
                continue
            v = item["value"]
            if isinstance(v, (dict, list)):
                msgs.append(f"pivot value {i}: the value must be a single text, number or true/false, or null for empty keys")
                continue
            canon = hashing.canonical_text(v, trim, case_sensitive)
            shown = "NULL" if v is None else repr(v)
            if canon in lookup:
                msgs.append(f"pivot value {shown} is listed twice" + ("" if case_sensitive else " (ignoring upper / lower case)"))
                continue
            name = item.get("column")
            if name in (None, ""):
                name = _derived_column("NULL" if canon is None else canon)
                if name is None:
                    msgs.append(f"pivot value {shown}: cannot make a column name from it; give it a column name")
                    continue
            elif not _is_name(name):
                msgs.append(f"pivot value {shown}: column name {name!r} is not valid (letters, digits and underscore, not starting with a digit)")
                continue
            if name in used:
                msgs.append(f"output column {name!r} is used twice (a pivot value and a group_by field or another pivot value)")
            used.add(name)
            lookup[canon] = len(columns)
            columns.append((name, v))
        other = c.get("other_column")
        if unexpected == "other":
            if not _is_name(other):
                msgs.append("config.other_column must be a valid new field name when unexpected is 'other'")
            elif other in used:
                msgs.append(f"other_column {other!r} is already used by another output column")
            else:
                used.add(other)
        elif other not in (None, ""):
            msgs.append("config.other_column only applies when unexpected is 'other'")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        self.group_by, self.key, self.value, self.fn = group_by, key, (value if fn != "count_all" else None), fn
        self.case_sensitive, self.trim, self.unexpected, self.missing = case_sensitive, trim, unexpected, missing
        self.columns = [n for n, _ in columns]
        self.lookup = lookup
        self.other_idx = None
        if unexpected == "other":
            self.other_idx = len(self.columns)
            self.columns.append(other)
        self.groups, self.pivoted, self.unexpected_rows, self.unexpected_seen = {}, 0, 0, {}
        self.details = {"pivot_columns": len(self.columns)}
        return list(group_by) + self.columns

    def _step(self, state, v):
        fn = self.fn
        if fn in ("first", "last", "single"):
            if v is None:
                return state
            if fn == "first":
                return v if state is None else state
            if fn == "last":
                return v
            if state is not None:
                raise _Duplicate()
            return v
        return _step(fn, state, v)

    def consume(self, rows):
        rejected, filtered = [], 0
        key, value, groups, group_by = self.key, self.value, self.groups, self.group_by
        lookup, canon, ncols = self.lookup, hashing.canonical_text, len(self.columns)
        cs, trim, fn = self.case_sensitive, self.trim, self.fn
        init = _initial(fn)
        for row in rows:
            kv = row[key]
            idx = lookup.get(None if kv is None else canon(kv, trim, cs))
            if idx is None:
                self.unexpected_rows += 1
                if len(self.unexpected_seen) < 10:
                    self.unexpected_seen[repr(kv)] = True
                if self.unexpected == "ignore":
                    filtered += 1
                    continue
                if self.unexpected == "reject":
                    rejected.append((row, "PIVOT_VALUE_UNEXPECTED",
                                     f"{key} = {kv!r} is not one of the configured pivot values: add it to the list, or set 'unexpected' to ignore or other"))
                    continue
                idx = self.other_idx
            gk = tuple([(ex._category(row[g]), row[g]) if row[g] is not None else None for g in group_by])
            entry = groups.get(gk)
            cell = entry[1][idx] if entry else _UNSET
            try:   # the new state first: a bad value never leaves a half-made group behind
                new = self._step(init if cell is _UNSET else cell, row[value] if value is not None else None)
            except ex.EvalError as exc:
                rejected.append((row, "PIVOT_ERROR", str(exc)))
                continue
            except _Duplicate:
                rejected.append((row, "PIVOT_DUPLICATE", f"more than one value for {key} = {kv!r} in this group (function 'single' needs exactly one): use another function, or clean the duplicates first"))
                continue
            if entry is None:
                if (len(groups) + 1) * ncols > _limit(self):
                    raise ResourceLimit(f"[{self.id}] {len(groups) + 1} groups x {ncols} pivot columns is more than {_limit(self)} cells to hold in memory; "
                                        f"filter earlier, group by fewer fields or raise settings.max_buffered_rows")
                entry = (tuple([row[g] for g in group_by]), [_UNSET] * ncols)
                groups[gk] = entry
            entry[1][idx] = new
            self.pivoted += 1
        return Batch([], rejected, filtered)

    def finish(self, batch_size):
        if not self.groups and not self.group_by:       # a total over no rows is still one row, like the Aggregator
            self.groups[()] = ((), [_UNSET] * len(self.columns))
        fill = 0 if self.missing == "zero" else None
        fn, names, group_by = self.fn, self.columns, self.group_by
        out = []
        for gvals, cells in self.groups.values():
            rec = dict(zip(group_by, gvals))
            for name, cell in zip(names, cells):
                rec[name] = fill if cell is _UNSET else _final(fn, cell)
            out.append(rec)
        seen = list(self.unexpected_seen)
        self.details = {"pivot_columns": len(names), "groups": len(out), "pivoted_rows": self.pivoted, "rows_with_unexpected_pivot_value": self.unexpected_rows}
        if seen:
            self.details["unexpected_pivot_values"] = ", ".join(seen) + (" …" if self.unexpected_rows and len(seen) == 10 else "")
        self.groups = {}
        for i in range(0, len(out), batch_size):
            yield out[i:i + batch_size]

    def balanced(self, st):
        d = self.details
        return st["rows_in"] == d.get("pivoted_rows", -1) + st["rejected"] + st["filtered"] and st["rows_out"] == d.get("groups", -1)


# ----------------------------------------------------------------------------- Unpivot
class UnpivotOp(Op):
    kind = "unpivot"

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        cols = _list_of_names("columns", c.get("columns"), in_fields, msgs, required=True)
        ids_cfg = c.get("id_columns")
        if ids_cfg is None:
            keep = [f for f in in_fields if f not in cols]
        else:
            keep = _list_of_names("id_columns", ids_cfg, in_fields, msgs)
            overlap = sorted(set(keep) & set(cols))
            if overlap:
                msgs.append(f"{', '.join(map(repr, overlap))} cannot be both unpivoted and an identifier field")
        name_col, value_col = c.get("name_column", "ATTRIBUTE"), c.get("value_column", "VALUE")
        for label, n in (("name_column", name_col), ("value_column", value_col)):
            if not _is_name(n):
                msgs.append(f"config.{label} must be a valid field name (letters, digits and underscore, not starting with a digit)")
            elif n in keep:
                msgs.append(f"{label} {n!r} is already one of the fields that stay: choose another name")
        if _is_name(name_col) and name_col == value_col:
            msgs.append("name_column and value_column must be different")
        typ = c.get("value_type", "auto")
        if typ != "auto" and typ not in TYPES:
            msgs.append(f"config.value_type must be 'auto' (keep the values as they are) or one of {TYPES}")
        if c.get("convert_errors", "reject") not in ("reject", "null"):
            msgs.append("config.convert_errors must be 'reject' (reject the row) or 'null' (use an empty value)")
        if "include_nulls" in c and not isinstance(c["include_nulls"], bool):
            msgs.append("config.include_nulls must be true or false")
        labels = c.get("labels") or {}
        if not isinstance(labels, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()):
            msgs.append("config.labels must map a column name to the text that goes in the name field")
            labels = {}
        else:
            msgs += [f"labels names {k!r}, which is not one of the unpivoted columns" for k in labels if k not in cols]
        pairs = [(col, labels.get(col) or col) for col in cols]
        shown = [lab for _, lab in pairs]
        dup = sorted({lab for lab in shown if shown.count(lab) > 1})
        if dup:
            msgs.append(f"the name field would hold {', '.join(map(repr, dup))} for more than one column: give each column its own label")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.pairs, self.keep, self.name_col, self.value_col = pairs, keep, name_col, value_col
        self.typ = None if typ == "auto" else typ
        self.to_null = c.get("convert_errors", "reject") == "null"
        self.include_nulls = c.get("include_nulls", False) is True
        self.kind_seen = None                 # in 'auto' mode the first value that is not NULL sets the kind every other value must have
        self.rows_done = self.emitted = self.skipped_nulls = self.nulled = 0
        self.details = {"values_written": 0, "nulls_skipped": 0}
        return keep + [name_col, value_col]

    def _cell(self, col, v, kind):
        """The value to write for one column, and the kind seen so far. Raises EvalError when it cannot be used."""
        if self.typ:
            try:
                return _coerce(v, self.typ), kind
            except ex.EvalError as exc:
                if self.to_null:
                    self.nulled += 1
                    return None, kind
                raise ex.EvalError(f"column {col}: {exc}")
        cat = ex._category(v)
        if kind is None:
            return v, cat
        if cat != kind:
            raise ex.EvalError(f"column {col} holds a {cat} value ({v!r}) but the other values are {kind}: choose a datatype to convert them to")
        return v, kind

    def process(self, rows):
        out, rejected = [], []
        keep, nc, vc, pairs, include = self.keep, self.name_col, self.value_col, self.pairs, self.include_nulls
        for row in rows:
            kind, cells, skipped = self.kind_seen, [], 0
            try:
                for col, label in pairs:
                    v = row[col]
                    if v is not None:
                        v, kind = self._cell(col, v, kind)
                    if v is None and not include:
                        skipped += 1
                        continue
                    cells.append((label, v))
            except ex.EvalError as exc:
                rejected.append((row, "UNPIVOT_ERROR", str(exc)))
                continue
            self.kind_seen = kind
            self.skipped_nulls += skipped
            base = {k: row[k] for k in keep}
            for label, v in cells:
                rec = base.copy()
                rec[nc] = label
                rec[vc] = v
                out.append(rec)
            self.rows_done += 1
            self.emitted += len(cells)
        self.details = {"values_written": self.emitted, "nulls_skipped": self.skipped_nulls}
        if self.nulled:
            self.details["values_set_to_null_after_failed_conversion"] = self.nulled
        return Batch(out, rejected, 0)

    def balanced(self, st):
        return st["rows_in"] == self.rows_done + st["rejected"] and st["rows_out"] == self.emitted


RESHAPE_OPS = {c.kind: c for c in (PivotOp, UnpivotOp)}
