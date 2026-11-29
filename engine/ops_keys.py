"""Key and cleansing transformations: Hash Key, Surrogate Key and Remove Null Rows.

Hash Key       a deterministic SHA-2 fingerprint of chosen columns, or of the entire row. The same values always
               give the same hash, in every run and in the HASH_KEY() expression function (engine/hashing.py).
Surrogate Key  a running number (1, 2, 3 ... or your own start and step) for each row of a run. It is NOT
               deterministic: the same row can get a different number in another run or in another row order.
Remove Null Rows
               drops rows where ANY or ALL of the selected columns are NULL, and discards them, sends them to a
               second output called "rejected", or counts them as rejected rows of the run.
"""
import re

from . import hashing
from .ops import Batch, Op, SpecError, TYPES

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _text_list(value):
    return isinstance(value, list) and all(isinstance(x, str) and x for x in value)


def _check_output_name(op, in_fields, msgs):
    name = op.config.get("output")
    if not isinstance(name, str) or not _NAME.match(name):
        msgs.append("config.output must be a valid new field name (letters, digits and underscore, not starting with a digit)")
    elif name in in_fields:
        msgs.append(f"output field {name!r} already exists upstream: choose a new name")
    return name


def _check_columns(label, columns, in_fields, msgs, required):
    if columns is None:
        columns = []
    if not _text_list(columns):
        msgs.append(f"config.{label} must be a list of field names")
        return []
    if required and not columns:
        msgs.append(f"config.{label} needs at least one field")
    msgs += [f"{label} field {c!r} does not exist upstream" for c in columns if c not in in_fields]
    dup = sorted({c for c in columns if columns.count(c) > 1})
    if dup:
        msgs.append(f"{label} lists {', '.join(map(repr, dup))} more than once")
    return columns


# ----------------------------------------------------------------------------- Hash Key
class HashKeyOp(Op):
    kind = "hash_key"

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        name = _check_output_name(self, in_fields, msgs)
        typ = c.get("type", "string")
        if typ not in ("string", "integer"):
            msgs.append("config.type must be 'string' (the hash as hex text) or 'integer' (its first 63 bits as a whole number)")
        scope = c.get("scope", "columns")
        if scope not in ("columns", "row"):
            msgs.append("config.scope must be 'columns' (the fields you choose) or 'row' (every incoming field)")
        algo = c.get("algorithm", "sha256")
        if algo not in hashing.ALGORITHMS:
            msgs.append(f"config.algorithm must be one of {hashing.ALGORITHMS}")
        nulls = c.get("null_handling", "marker")
        if nulls not in hashing.NULL_MODES:
            msgs.append(f"config.null_handling must be one of {hashing.NULL_MODES}")
        for flag in ("trim", "case_sensitive"):
            if flag in c and not isinstance(c[flag], bool):
                msgs.append(f"config.{flag} must be true or false")
        if "salt" in c and not isinstance(c["salt"], str):
            msgs.append("config.salt must be text")
        length = c.get("length")
        if length is not None:
            if isinstance(length, bool) or not isinstance(length, int) or not 8 <= length <= 128:
                msgs.append("config.length must be a whole number from 8 to 128 (hex characters kept)")
            elif typ == "integer":
                msgs.append("config.length only applies to type 'string'")

        if scope == "columns":
            columns = _check_columns("columns", c.get("columns"), in_fields, msgs, required=True)
            if c.get("exclude"):
                msgs.append("config.exclude only applies to scope 'row': with scope 'columns' list just the fields to hash")
            used = list(columns)                                  # exactly the order you listed
        else:
            if c.get("columns"):
                msgs.append("scope 'row' hashes every incoming field: remove config.columns, or use scope 'columns'")
            exclude = _check_columns("exclude", c.get("exclude"), in_fields, msgs, required=False)
            used = sorted(f for f in in_fields if f not in exclude)  # sorted by name, so the hash does not depend on the field order
            if not used and not msgs:
                msgs.append("every incoming field is excluded: there is nothing to hash")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.name, self.typ, self.used, self.length = name, typ, used, length
        self.opts = {"algorithm": algo, "salt": c.get("salt", ""), "null_handling": nulls,
                     "trim": bool(c.get("trim", False)), "case_sensitive": c.get("case_sensitive", True) is not False}
        self.details = {"hashed_fields": len(used)}
        return list(in_fields) + [name]

    def process(self, rows):
        good, rejected = [], []
        make = hashing.hash_int if self.typ == "integer" else hashing.hash_hex
        for row in rows:
            try:
                key = make([row[f] for f in self.used], **self.opts)
            except (TypeError, ValueError, UnicodeError) as exc:
                rejected.append((row, "HASH_ERROR", f"cannot hash this row: {exc}"))
                continue
            if self.length and self.typ == "string":
                key = key[:self.length]
            good.append({**row, self.name: key})
        return Batch(good, rejected, 0)


# ----------------------------------------------------------------------------- Surrogate Key
class SurrogateKeyOp(Op):
    kind = "surrogate_key"

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        name = _check_output_name(self, in_fields, msgs)
        typ = c.get("type", "integer")
        if typ not in ("integer", "string"):
            msgs.append("config.type must be 'integer' or 'string' (the prefix followed by the number)")
        start, step = c.get("start", 1), c.get("step", 1)
        for label, v in (("start", start), ("step", step)):
            if isinstance(v, bool) or not isinstance(v, int):
                msgs.append(f"config.{label} must be a whole number")
        if isinstance(step, int) and not isinstance(step, bool) and step == 0:
            msgs.append("config.step cannot be 0: every row needs a different number")
        prefix = c.get("prefix", "")
        if not isinstance(prefix, str):
            msgs.append("config.prefix must be text")
        elif prefix and typ == "integer":
            msgs.append("config.prefix only applies to type 'string'")
        width = c.get("width")
        if width is not None:
            if isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= 40:
                msgs.append("config.width must be a whole number from 1 to 40 (the number is padded with zeros to this width)")
            elif typ == "integer":
                msgs.append("config.width only applies to type 'string'")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.name, self.typ, self.step, self.prefix, self.width = name, typ, step, prefix, width
        self.next = start
        self.details = {"first_key": None, "last_key": None}
        return list(in_fields) + [name]

    def _render(self, n):
        if self.typ == "integer":
            return n
        return f"{self.prefix}{str(n).zfill(self.width) if self.width else n}"

    def process(self, rows):
        out = []
        for row in rows:
            n = self.next
            self.next += self.step
            if self.details["first_key"] is None:
                self.details["first_key"] = self._render(n)
            self.details["last_key"] = self._render(n)
            out.append({**row, self.name: self._render(n)})
        return Batch(out, [], 0)


# ----------------------------------------------------------------------------- Remove Null Rows
REMOVE_WHEN = ("any", "all")
REJECT_MODES = ("discard", "route", "reject")


class RemoveNullRowsOp(Op):
    """Rows are removed when ANY (or ALL) of the selected columns are NULL. What happens to the removed rows:
      discard  they are dropped and counted as Filtered
      route    they leave through the second output, "rejected" (link it to any node, for example a target)
      reject   they are counted as rejected rows of the run (code NULL_ROW): they appear in the run's reject file
               and fall under the mapping's error policy and error threshold
    """
    kind = "remove_null_rows"
    shape = "split"
    output_ports = ("out", "rejected")

    def out_fields(self, in_fields):
        c, msgs = self.config, []
        columns = _check_columns("columns", c.get("columns"), in_fields, msgs, required=True)
        when = c.get("remove_when", "any")
        if when not in REMOVE_WHEN:
            msgs.append("config.remove_when must be 'any' (remove a row when any selected field is NULL) or 'all' (only when every selected field is NULL)")
        mode = c.get("rejected_rows", "discard")
        if mode not in REJECT_MODES:
            msgs.append(f"config.rejected_rows must be one of {REJECT_MODES}")
        if "blank_as_null" in c and not isinstance(c["blank_as_null"], bool):
            msgs.append("config.blank_as_null must be true or false")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])
        self.columns, self.when, self.mode = columns, when, mode
        self.blank = c.get("blank_as_null", False) is True
        self.d = {"rows_checked": 0, "rows_kept": 0, "rows_removed": 0, "rows_routed": 0}
        for col in columns:
            self.d[f"nulls_in_{col}"] = 0
        self.details = self.d
        return list(in_fields)

    def link_errors(self):
        linked = "rejected" in self.linked_outputs
        if self.mode == "route" and not linked:
            return [f"[{self.id}] rejected_rows is 'route': link the 'rejected' output to a node, or choose 'discard' or 'reject'"]
        if linked and self.mode != "route":
            return [f"[{self.id}] the 'rejected' output is linked but rejected_rows is {self.mode!r}, so nothing would arrive there: choose 'route'"]
        return []

    def _is_null(self, v):
        return v is None or (self.blank and isinstance(v, str) and v.strip() == "")

    def process(self, rows):
        keep, removed, rejected, filtered = [], [], [], 0
        d = self.d
        for row in rows:
            nulls = [col for col in self.columns if self._is_null(row[col])]
            for col in nulls:
                d[f"nulls_in_{col}"] += 1
            drop = bool(nulls) if self.when == "any" else len(nulls) == len(self.columns)
            d["rows_checked"] += 1
            if not drop:
                keep.append(row)
                d["rows_kept"] += 1
                continue
            d["rows_removed"] += 1
            if self.mode == "route":
                removed.append(row)
                d["rows_routed"] += 1
            elif self.mode == "reject":
                rejected.append((row, "NULL_ROW", f"NULL in {', '.join(nulls)} ({'any' if self.when == 'any' else 'all'} of the selected fields)"))
            else:
                filtered += 1
        return Batch(keep, rejected, filtered, ports={"rejected": removed})

    def balanced(self, st):
        return st["rows_in"] == st["rows_out"] + st["rejected"] + st["filtered"] + self.d["rows_routed"] \
            and self.d["rows_checked"] == self.d["rows_kept"] + self.d["rows_removed"]


KEY_OPS = {c.kind: c for c in (HashKeyOp, SurrogateKeyOp, RemoveNullRowsOp)}
