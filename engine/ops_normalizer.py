"""Normalizer (M36): turn repeating columns (or repeating groups of columns) into rows.

    EMP_ID EMP_NAME SKILL_1 SKILL_2 SKILL_3          EMP_ID EMP_NAME SKILL  OCCURRENCE
    101    John     Java    Python  SQL        ->    101    John     Java   1
                                                     101    John     Python 2
                                                     101    John     SQL    3

Streaming operator, one input and one output. Nothing is buffered: one input record gives at most
(number of repeating columns) output records, which are created and passed on at once.

Configuration (`config`)
------------------------
groups               list of repeating groups. Each group: name (identifier of the group, also the default value of the
                     group field), output (name of the output field that receives the values; default = name), type
                     ('auto' = the common datatype of the columns when it is known, otherwise one of TYPES: values are
                     converted), enabled (default true), group_id (text written to the group field; default = name) and
                     columns: list of {column, occurrence, enabled}. `occurrence` is the occurrence number of that column
                     inside the group (default: its position in the list, 1, 2, 3 ...); numbers must be whole, >= 1 and
                     unique inside the group. Output order inside a group is by occurrence number.
keep                 list of the fields that are carried over unchanged (default: every field that is not a repeating
                     column). Fields of a disabled group / disabled column are ordinary fields and are carried over.
group_field          optional output field that receives the group_id (sequential mode only)
source_field         optional output field that receives the NAME of the input column the value came from (sequential only)
occurrence_field     optional output field (integer) that receives the occurrence number (default OCCURRENCE; '' = none)
occurrence_numbering 'position' (the configured occurrence number of the column; default for sequential mode) or
                     'sequence' (1, 2, 3 ... over the values that are actually written; the only possibility, and the
                     default, in align mode)
multi_group          what several enabled groups mean (see below): 'sequential' (default) or 'align'
null_handling        'skip' (default: a NULL repeating value gives no row) or 'emit' (row with a NULL value)
empty_handling       text that is empty (or blank, see blank_handling): 'skip' (default), 'keep' (row with the text as it is)
                     or 'null' (row with a NULL value)
blank_handling       'as_empty' (default: text of spaces only is treated like empty text) or 'as_value' (it is a value)
empty_record         what happens to an input record that produced no row at all (every repeating value skipped):
                     'drop' (default) or 'keep_one' (one row: kept fields, NULL values, occurrence NULL)
missing_columns      'error' (default: a repeating column that does not exist upstream is a design error) or 'ignore'
on_error             a value that cannot be converted to the output datatype: 'reject' (default: the input record is
                     rejected, code NORMALIZER_ERROR) or 'null' (the value is written as NULL)
description          free text, not used

Several repeating groups (never a Cartesian product)
-----------------------------------------------------
sequential  every group is expanded independently, one after the other, in the order of the group list. The output rows of one
            group have NULL in the output fields of the other groups. Row count = sum over the groups. Groups may share one
            output field (for example SKILL and CERT both into ITEM, told apart by group_field) when their datatypes agree.
align       the groups are zipped: row k holds the k-th written value of every group, a group with fewer values has NULL.
            Row count = the largest number of values of any group. Output fields must be different; group_field and
            source_field are not available (one row belongs to several groups); the occurrence is the row number k.
A product of the groups (every value of one with every value of the other) is NOT offered.

Determinism: records leave in input order; inside a record by group order, then occurrence number; the output field order is
kept fields (input order), output fields (group order), group field, source field, occurrence field.
"""
import re

from . import expression as ex
from .ops import TYPES, Batch, Op, SpecError, _coerce

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_GROUPS = 50
MAX_COLUMNS_PER_GROUP = 1000
MULTI_GROUP = ("sequential", "align")
NULL_MODES = ("skip", "emit")
EMPTY_MODES = ("skip", "keep", "null")
BLANK_MODES = ("as_empty", "as_value")
EMPTY_RECORD = ("drop", "keep_one")
MISSING = ("error", "ignore")
ON_ERROR = ("reject", "null")
NUMBERING = ("position", "sequence")
_NUMERIC_ORDER = ("integer", "decimal", "float")


def _is_name(n):
    return isinstance(n, str) and bool(_NAME.match(n))


def _is_whole(n):
    return isinstance(n, int) and not isinstance(n, bool)


def common_type(types):
    """The one datatype that holds every value of `types` (a list of known datatypes), or (None, problem text).
    Numbers widen (integer < decimal < float); every other datatype only matches itself."""
    kinds = sorted({t for t in types if t})
    if not kinds:
        return None, None
    if len(kinds) == 1:
        return kinds[0], None
    if all(k in _NUMERIC_ORDER for k in kinds):
        return max(kinds, key=_NUMERIC_ORDER.index), None
    return None, "its columns have datatypes that do not fit together (" + ", ".join(kinds) + ")"


class NormalizerOp(Op):
    kind = "normalizer"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.upstream_types, self.out_type_map = {}, {}
        self.details = {}

    # ------------------------------------------------------------------ schema and validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        in_types = self.upstream_types if isinstance(self.upstream_types, dict) else {}
        for key, allowed, default in (("multi_group", MULTI_GROUP, "sequential"), ("null_handling", NULL_MODES, "skip"),
                                      ("empty_handling", EMPTY_MODES, "skip"), ("blank_handling", BLANK_MODES, "as_empty"),
                                      ("empty_record", EMPTY_RECORD, "drop"), ("missing_columns", MISSING, "error"),
                                      ("on_error", ON_ERROR, "reject")):
            if c.get(key, default) not in allowed:
                msgs.append(f"config.{key} must be one of {', '.join(map(repr, allowed))}")
        if c.get("occurrence_numbering") is not None and c["occurrence_numbering"] not in NUMBERING:
            msgs.append(f"config.occurrence_numbering must be one of {', '.join(map(repr, NUMBERING))}")
        groups_cfg = c.get("groups")
        if not isinstance(groups_cfg, list):
            msgs.append("config.groups must be a list of repeating groups")
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        ignore_missing = c.get("missing_columns", "error") == "ignore"
        groups, group_names, claimed = [], [], {}      # claimed: column -> group name (a column can repeat in only one place)
        for i, g in enumerate(groups_cfg, 1):
            if not isinstance(g, dict):
                msgs.append(f"group {i} must be an object")
                continue
            name = g.get("name")
            tag = f"group {name!r}" if isinstance(name, str) and name else f"group {i}"
            if not _is_name(name):
                msgs.append(f"{tag}: the group name must be a valid name (letters, digits and underscore, not starting with a digit)")
            elif name in group_names:
                msgs.append(f"{tag} is configured more than once: group names must be unique")
            else:
                group_names.append(name)
            if g.get("enabled", True) is False:
                continue
            groups.append((i, tag, g))
        if not groups_cfg:
            msgs.append("no repeating group is configured: add a group and choose its input columns")
        elif not groups and not msgs:
            msgs.append("every repeating group is disabled: enable at least one group")

        compiled = []                                   # per enabled group: dict(name, tag, output, type, group_id, cols[(column, occurrence)])
        for i, tag, g in groups:
            out = g.get("output") or g.get("name")
            if not _is_name(out):
                msgs.append(f"{tag}: the output field {out!r} is not a valid name (letters, digits and underscore, not starting with a digit)")
            typ = g.get("type", "auto")
            if typ != "auto" and typ not in TYPES:
                msgs.append(f"{tag}: type must be 'auto' or one of {', '.join(TYPES)}")
            cols_cfg = g.get("columns")
            if not isinstance(cols_cfg, list):
                msgs.append(f"{tag}: columns must be a list of input columns")
                continue
            if g.get("group_id") is not None and not isinstance(g["group_id"], str):
                msgs.append(f"{tag}: group_id must be text")
            cols, occ_seen = [], {}
            for j, col in enumerate(cols_cfg, 1):
                if isinstance(col, str):
                    col = {"column": col}
                if not isinstance(col, dict):
                    msgs.append(f"{tag}: column {j} must be an object with 'column' and optionally 'occurrence'")
                    continue
                if col.get("enabled", True) is False:
                    continue
                cname = col.get("column")
                if not isinstance(cname, str) or not cname:
                    msgs.append(f"{tag}: column {j} has no input column chosen")
                    continue
                if cname not in in_fields:
                    if ignore_missing:
                        continue
                    msgs.append(f"{tag}: input column {cname!r} does not exist upstream")
                    continue
                occ = col.get("occurrence")
                if occ is None:                         # no number given: the position among the listed columns
                    occ = j
                if not _is_whole(occ) or occ < 1:
                    msgs.append(f"{tag}: the occurrence of {cname!r} must be a whole number of 1 or more (got {occ!r})")
                    continue
                if occ in occ_seen:
                    msgs.append(f"{tag}: occurrence {occ} is used by both {occ_seen[occ]!r} and {cname!r}: occurrence numbers must be unique inside a group")
                    continue
                occ_seen[occ] = cname
                if cname in claimed:
                    if claimed[cname] == g.get("name"):
                        msgs.append(f"{tag}: input column {cname!r} is listed more than once")
                    else:
                        msgs.append(f"input column {cname!r} is assigned to both group {claimed[cname]!r} and {tag}: a column can repeat in only one group")
                    continue
                claimed[cname] = g.get("name")
                cols.append((cname, occ))
            if not cols and len(cols_cfg) == 0:
                msgs.append(f"{tag} has no input columns: choose the columns that repeat")
            elif not cols and not any(m.startswith(tag) for m in msgs):
                msgs.append(f"{tag} has no usable input column" + (" (all were missing upstream or disabled)" if ignore_missing or cols_cfg else ""))
            cols.sort(key=lambda x: x[1])
            known = [in_types.get(cn) for cn, _ in cols]
            if typ == "auto":
                t, problem = common_type([x for x in known if x])
                if problem:
                    msgs.append(f"{tag}: {problem}: choose an output datatype to convert them to")
            else:
                t = typ
            compiled.append({"name": g.get("name"), "tag": tag, "output": out, "type": t, "explicit": typ != "auto",
                             "group_id": g.get("group_id") if isinstance(g.get("group_id"), str) and g.get("group_id") != "" else g.get("name"),
                             "cols": cols})

        mode = c.get("multi_group", "sequential") if c.get("multi_group", "sequential") in MULTI_GROUP else "sequential"
        multi = len(compiled) > 1
        # names of the generated fields
        occ_field = c.get("occurrence_field", "OCCURRENCE")
        group_field, source_field = c.get("group_field") or "", c.get("source_field") or ""
        for label, n in (("occurrence_field", occ_field), ("group_field", group_field), ("source_field", source_field)):
            if n not in (None, "") and not _is_name(n):
                msgs.append(f"config.{label} {n!r} is not a valid name (letters, digits and underscore, not starting with a digit)")
        if mode == "align" and multi:
            if group_field:
                msgs.append("group_field cannot be used when several groups are aligned (one output row belongs to several groups): use multi_group 'sequential' or remove the field")
            if source_field:
                msgs.append("source_field cannot be used when several groups are aligned (one output row takes values from several columns): use multi_group 'sequential' or remove the field")
            if c.get("occurrence_numbering") == "position":
                msgs.append("occurrence_numbering 'position' is not possible when several groups are aligned: use 'sequence' (the row number of the zipped groups)")
        numbering = c.get("occurrence_numbering") or ("sequence" if mode == "align" and multi else "position")

        # keep fields
        repeating = set(claimed)
        keep_cfg = c.get("keep")
        if keep_cfg is None:
            keep = [f for f in in_fields if f not in repeating]
        elif not isinstance(keep_cfg, list) or not all(isinstance(x, str) and x for x in keep_cfg):
            msgs.append("config.keep must be a list of field names")
            keep = []
        else:
            keep = []
            for f in keep_cfg:
                if f not in in_fields:
                    msgs.append(f"kept field {f!r} does not exist upstream")
                elif f in repeating:
                    msgs.append(f"kept field {f!r} is also a repeating column of group {claimed[f]!r}: a column is either carried over or normalized")
                elif f in keep:
                    msgs.append(f"kept field {f!r} is listed more than once")
                else:
                    keep.append(f)

        # output names, conflicts, shared outputs
        outs, out_types = [], {}
        for g in compiled:
            o = g["output"]
            if not _is_name(o):
                continue
            if o in outs:
                if mode == "align" and multi:
                    msgs.append(f"{g['tag']}: output field {o!r} is already used by another group: aligned groups need different output fields")
                elif out_types.get(o) != g["type"] and (out_types.get(o) or g["type"]):
                    msgs.append(f"{g['tag']}: output field {o!r} is shared with another group but their datatypes differ ({out_types.get(o) or 'unknown'} / {g['type'] or 'unknown'}): choose the same output datatype")
            else:
                outs.append(o)
                out_types[o] = g["type"]
        generated = [n for n in (group_field, source_field, occ_field) if n]
        taken = {}
        for label, names in (("a kept field", keep), ("an output field", outs), ("a generated field", generated)):
            for n in names:
                key = str(n).lower()
                if key in taken:
                    msgs.append(f"the name {n!r} is used twice in the output ({taken[key]} and {label}): rename one of them")
                else:
                    taken[key] = label
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in dict.fromkeys(msgs)])

        # ---- compiled state
        self.mode, self.multi = mode, multi
        self.groups = compiled
        self.keep, self.outs = keep, outs
        self.group_field, self.source_field, self.occ_field = group_field, source_field, occ_field or ""
        self.sequence = numbering == "sequence"
        self.skip_null = c.get("null_handling", "skip") == "skip"
        self.empty_mode = c.get("empty_handling", "skip")
        self.blank_as_empty = c.get("blank_handling", "as_empty") == "as_empty"
        self.keep_one = c.get("empty_record", "drop") == "keep_one"
        self.to_null = c.get("on_error", "reject") == "null"
        names = keep + outs + [n for n in (group_field, source_field, occ_field) if n]
        self.template = {n: None for n in names}
        self.out_type_map = {n: t for n, t in {f: in_types.get(f) for f in keep}.items() if t}
        self.out_type_map.update({o: t for o, t in out_types.items() if t})
        if group_field:
            self.out_type_map[group_field] = "string"
        if source_field:
            self.out_type_map[source_field] = "string"
        if occ_field:
            self.out_type_map[occ_field] = "integer"
        self.rows_done = self.emitted = 0
        self.records_without_output = self.values_skipped = self.values_nulled = 0
        self.details = {"values_written": 0, "values_skipped": 0, "records_without_output": 0}
        return names

    # ------------------------------------------------------------------ execution
    def _value(self, v):
        """Classify one repeating value. Returns (write?, value)."""
        if v is None:
            return (not self.skip_null), None
        if isinstance(v, str) and (v == "" or (self.blank_as_empty and not v.strip())):
            if self.empty_mode == "skip":
                return False, None
            return True, (v if self.empty_mode == "keep" else None)
        return True, v

    def _convert(self, g, col, v, tally):
        """The value converted to the group's chosen output datatype. 'auto' keeps the value as it is."""
        if v is None or not g["explicit"]:
            return v
        try:
            return _coerce(v, g["type"])
        except ex.EvalError as exc:
            if self.to_null:
                tally[1] += 1
                return None
            raise ex.EvalError(f"column {col}: {exc}")

    def _values(self, row, g, tally):
        """The values to write for one group of one record: [(occurrence, column, value)], already filtered and converted.
        `tally` = [values skipped, values set to NULL]; it is added to the statistics only when the record was accepted."""
        out = []
        for col, occ in g["cols"]:
            write, v = self._value(row[col])
            if not write:
                tally[0] += 1
                continue
            out.append((occ, col, self._convert(g, col, v, tally)))
        return out

    def process(self, rows):
        out, rejected = [], []
        keep, tmpl = self.keep, self.template
        gf, sf, of, seq = self.group_field, self.source_field, self.occ_field, self.sequence
        for row in rows:
            tally = [0, 0]
            try:
                per_group = [(g, self._values(row, g, tally)) for g in self.groups]
            except ex.EvalError as exc:
                rejected.append((row, "NORMALIZER_ERROR", str(exc)))
                continue
            self.values_skipped += tally[0]
            self.values_nulled += tally[1]
            base = {k: row[k] for k in keep}
            made = 0
            if self.mode == "align" and self.multi:
                width = max((len(v) for _, v in per_group), default=0)
                for k in range(width):
                    rec = tmpl.copy()
                    rec.update(base)
                    for g, vals in per_group:
                        if k < len(vals):
                            rec[g["output"]] = vals[k][2]
                    if of:
                        rec[of] = k + 1
                    out.append(rec)
                    made += 1
            else:
                for g, vals in per_group:
                    for n, (occ, col, v) in enumerate(vals, 1):
                        rec = tmpl.copy()
                        rec.update(base)
                        rec[g["output"]] = v
                        if gf:
                            rec[gf] = g["group_id"]
                        if sf:
                            rec[sf] = col
                        if of:
                            rec[of] = n if seq else occ
                        out.append(rec)
                        made += 1
            if not made:
                self.records_without_output += 1
                if self.keep_one:
                    rec = tmpl.copy()
                    rec.update(base)
                    out.append(rec)
                    made = 1
            self.rows_done += 1
            self.emitted += made
        self.details = {"values_written": self.emitted - (self.records_without_output if self.keep_one else 0),
                        "values_skipped": self.values_skipped, "records_without_output": self.records_without_output}
        if self.values_nulled:
            self.details["values_set_to_null_after_failed_conversion"] = self.values_nulled
        return Batch(out, rejected, 0)

    def balanced(self, st):
        return st["rows_in"] == self.rows_done + st["rejected"] and st["rows_out"] == self.emitted


NORMALIZER_OPS = {NormalizerOp.kind: NormalizerOp}
