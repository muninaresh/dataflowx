"""Data quality transformations: Data Validation.

Data Validation checks every incoming record against a list of rules (engine/validation_rules.py) and decides, record by
record, whether it is valid. Every enabled rule is evaluated for every record, so the failure details are complete and a
record never gets a different answer because of the order of the rules, the batch size or the invalid-record setting.

Outputs (named like the ports in the designer)
    out      the valid records. Only with metadata (valid_metadata, or invalid_rows 'flag') do they carry the validation columns.
    invalid  the invalid records: every original field, unchanged, plus the validation columns (status, error count, failed
             rules, failed columns, expected condition, actual values, messages, details). Only used by invalid_rows 'route'.

What happens to invalid records (config.invalid_rows)
    route    leave through the 'invalid' output (link it to any node, for example a target file). Default.
    discard  dropped, counted as Filtered.
    reject   counted as rejected rows of the run (code VALIDATION_FAILED): reject file, error policy and error limit apply.
    flag     nothing is separated: every record leaves through 'out' and carries the validation columns.

When a record is invalid (config.invalid_when)
    any            any enabled rule fails (optional rules too)
    any_mandatory  any MANDATORY rule fails; optional rules only mark the record WARNING (default)
    all_mandatory  every mandatory rule fails
    combination    every rule of at least one group in config.invalid_groups fails, for example [["Quantity","Salary"]]

Status values: VALID, WARNING (valid, but at least one rule failed) and INVALID.

Data protection: messages and logs never contain a value unless config.actual_value is 'masked' or 'full' and the rule is
not marked sensitive. The records themselves are never altered or logged by this node.
"""
import json
import re

from .ops import Batch, Op, SpecError
from .validation_rules import RuleError, compile_rule

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CONFIG_VERSION = 1
INVALID_ROWS = ("route", "discard", "reject", "flag")
INVALID_WHEN = ("any", "any_mandatory", "all_mandatory", "combination")
ACTUAL_VALUE = ("none", "masked", "full")
META_KEYS = {  # key -> (default column name, datatype)
    "status": ("VALIDATION_STATUS", "string"), "error_count": ("VALIDATION_ERROR_COUNT", "integer"),
    "failed_rules": ("VALIDATION_FAILED_RULES", "string"), "failed_columns": ("VALIDATION_FAILED_COLUMNS", "string"),
    "expected": ("VALIDATION_EXPECTED", "string"), "actual_values": ("VALIDATION_ACTUAL_VALUES", "string"),
    "messages": ("VALIDATION_MESSAGES", "string"), "details": ("VALIDATION_DETAILS", "string"),
}
DEFAULT_METADATA = {k: META_KEYS[k][0] for k in ("status", "error_count", "failed_rules", "failed_columns", "messages")}
_KNOWN = {"config_version", "rules", "invalid_rows", "invalid_when", "invalid_groups", "metadata", "valid_metadata", "actual_value"}
_SHOWN_MAX = 100
_MESSAGE_MAX = 500


def mask_text(text):
    """Keeps the first and last character: 'jane.doe' -> 'j******e'. Short values are hidden completely."""
    if len(text) <= 2:
        return "***"
    return text[0] + "*" * min(len(text) - 2, 6) + text[-1]


class DataValidationOp(Op):
    kind = "data_validation"
    shape = "split"
    output_ports = ("out", "invalid")

    # ------------------------------------------------------------------------------ configuration
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        unknown = sorted(set(c) - _KNOWN)
        if unknown:
            msgs.append(f"unknown setting(s): {', '.join(unknown)}")
        version = c.get("config_version", CONFIG_VERSION)
        if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= CONFIG_VERSION:
            msgs.append(f"config_version {version!r} is not supported by this version of DataFlowX (supported: 1 to {CONFIG_VERSION})")
        handling = c.get("invalid_rows", "route")
        if handling not in INVALID_ROWS:
            msgs.append(f"invalid_rows must be one of {INVALID_ROWS}")
        when = c.get("invalid_when", "any_mandatory")
        if when not in INVALID_WHEN:
            msgs.append(f"invalid_when must be one of {INVALID_WHEN}")
        policy = c.get("actual_value", "none")
        if policy not in ACTUAL_VALUE:
            msgs.append(f"actual_value must be one of {ACTUAL_VALUE}: it decides whether the offending value appears in messages and details")
        valid_meta = c.get("valid_metadata", False)
        if not isinstance(valid_meta, bool):
            msgs.append("valid_metadata must be true or false")
        meta = self._metadata(c.get("metadata", DEFAULT_METADATA), in_fields, policy, msgs)
        if handling == "flag" and not meta and not msgs:
            msgs.append("invalid_rows 'flag' marks records instead of separating them: choose at least one validation column in metadata")

        rules_cfg = c.get("rules")
        compiled, names, disabled = [], set(), set()
        if not isinstance(rules_cfg, list) or not rules_cfg:
            msgs.append("config.rules must be a list with at least one validation rule")
            rules_cfg = []
        params = self.ctx["params"]
        for n, cfg in enumerate(rules_cfg, 1):
            label = f"rule {cfg.get('name')!r}" if isinstance(cfg, dict) and cfg.get("name") else f"rule #{n}"
            enabled = not isinstance(cfg, dict) or cfg.get("enabled", True) is not False
            try:
                rule = compile_rule(cfg, in_fields, params)
            except RuleError as exc:
                if enabled:
                    msgs += [f"{label}: {m}" for m in exc.messages]
                if isinstance(cfg, dict) and isinstance(cfg.get("name"), str) and cfg["name"].strip():
                    nm = cfg["name"].strip()
                    if nm in names or nm in disabled:
                        msgs.append(f"{label}: the name is used by another rule: rule names must be unique")
                    (disabled if not enabled else names).add(nm)
                continue
            if rule.name in names or rule.name in disabled:
                msgs.append(f"{label}: the name is used by another rule: rule names must be unique")
                continue
            if rule.enabled:
                names.add(rule.name)
                compiled.append(rule)
            else:
                disabled.add(rule.name)
        if rules_cfg and not compiled and not msgs:
            msgs.append("every rule is disabled: enable at least one rule")

        groups = self._groups(c, when, compiled, disabled, msgs)
        n_mandatory = sum(1 for r in compiled if r.mandatory)
        if when == "all_mandatory" and compiled and n_mandatory == 0:
            msgs.append("invalid_when 'all_mandatory' needs at least one mandatory rule")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        self.rules, self.handling, self.when, self.policy = compiled, handling, when, policy
        self.valid_meta = handling == "flag" or valid_meta is True
        self.meta = meta                                   # [(key, column name)]
        self.mandatory = [r.mandatory for r in compiled]
        self.n_mandatory, self.groups = n_mandatory, groups
        self.plan = [(i, r.column, r.fn, r.sees_null, r.null_reason, r.row_rule) for i, r in enumerate(compiled)]
        self.counts = [0] * len(compiled)
        self.blank_meta = {col: (0 if key == "error_count" else "VALID" if key == "status" else None) for key, col in meta}
        self.d = {"rows_checked": 0, "rows_valid": 0, "rows_warning": 0, "rows_invalid": 0, "rows_to_invalid_output": 0, "failed_rule_total": 0}
        for r in compiled:
            self.d[f"rule_failed:{r.name}"] = 0
        self.details = self.d
        meta_cols = [col for _, col in meta]
        invalid_fields = list(in_fields) + meta_cols
        self.extra_fields = {"invalid": invalid_fields}
        return invalid_fields if self.valid_meta else list(in_fields)

    def _metadata(self, raw, in_fields, policy, msgs):
        if not isinstance(raw, dict):
            msgs.append("metadata must map each validation column to the field name it gets, for example {\"status\": \"VALIDATION_STATUS\"}")
            return []
        out, used = [], set()
        for key in raw:
            if key not in META_KEYS:
                msgs.append(f"metadata: unknown validation column {key!r}; choose from {', '.join(META_KEYS)}")
        for key in META_KEYS:                      # always in this fixed order: the database does not keep the order of JSON keys, and the columns must not move after a save
            if key not in raw:
                continue
            col = raw[key]
            if col in (None, ""):
                continue
            if not isinstance(col, str) or not _NAME.match(col):
                msgs.append(f"metadata {key}: {col!r} is not a valid field name (letters, digits and underscore, not starting with a digit)")
            elif col in in_fields:
                msgs.append(f"metadata {key}: field {col!r} already exists upstream: choose a new name")
            elif col in used:
                msgs.append(f"metadata: field name {col!r} is used twice")
            elif key == "actual_values" and policy == "none":
                msgs.append("metadata actual_values stays empty while actual_value is 'none': choose 'masked' or 'full', or remove this column")
            else:
                used.add(col)
                out.append((key, col))
        return out

    def _groups(self, c, when, compiled, disabled, msgs):
        raw = c.get("invalid_groups")
        if when != "combination":
            if raw:
                msgs.append("invalid_groups only applies to invalid_when 'combination'")
            return []
        if not isinstance(raw, list) or not raw or not all(isinstance(g, list) and g and all(isinstance(n, str) for n in g) for g in raw):
            msgs.append("invalid_when 'combination' needs invalid_groups: a list of groups, each a list of rule names that must ALL fail, for example [[\"Quantity\", \"Salary\"]]")
            return []
        index = {r.name: i for i, r in enumerate(compiled)}
        groups = []
        for g in raw:
            idx = []
            for n in g:
                if n in index:
                    idx.append(index[n])
                elif n in disabled:
                    msgs.append(f"invalid_groups refers to rule {n!r}, which is disabled: enable it or remove it from the group")
                else:
                    msgs.append(f"invalid_groups refers to rule {n!r}, which does not exist")
            groups.append(tuple(sorted(set(idx))))
        return groups

    def link_errors(self):
        linked = "invalid" in self.linked_outputs
        if self.handling == "route" and not linked:
            return [f"[{self.id}] invalid_rows is 'route': link the 'invalid' output to a node, or choose 'discard', 'reject' or 'flag'"]
        if linked and self.handling != "route":
            return [f"[{self.id}] the 'invalid' output is linked but invalid_rows is {self.handling!r}, so nothing would arrive there: choose 'route'"]
        return []

    # ------------------------------------------------------------------------------ details of one failure
    def _shown(self, rule, value):
        """The value as it may appear in messages, or None when it must stay hidden."""
        if self.policy == "none" or rule.sensitive or rule.row_rule:
            return None
        text = "NULL" if value is None else (value if isinstance(value, str) else self._text(value))
        if self.policy == "masked" and value is not None:
            text = mask_text(text)
        return text if len(text) <= _SHOWN_MAX else text[:_SHOWN_MAX - 1] + "…"

    @staticmethod
    def _text(value):
        from .expression import to_text
        return to_text(value)

    @staticmethod
    def _message(rule, reason, shown):
        if rule.message:
            text = (rule.message.replace("{column}", rule.column or "").replace("{rule}", rule.name).replace("{expected}", rule.expected)
                    .replace("{reason}", reason).replace("{value}", shown if shown is not None else "[hidden]"))
        elif rule.row_rule:
            text = f"{rule.name}: {reason}"
        else:
            text = f"{rule.column} {reason}"
        return text if len(text) <= _MESSAGE_MAX else text[:_MESSAGE_MAX - 1] + "…"

    def _failures(self, fails):
        out = []
        for i, reason, value in fails:
            r = self.rules[i]
            shown = self._shown(r, value)
            out.append((r, shown, self._message(r, reason, shown)))
        return out

    def _meta_values(self, status, failures, fails):
        want = {key for key, _ in self.meta}
        vals = {}
        if "status" in want:
            vals["status"] = status
        if "error_count" in want:
            vals["error_count"] = len(fails)
        if "failed_rules" in want:
            vals["failed_rules"] = ", ".join(r.name for r, _, _ in failures) or None
        if "failed_columns" in want:
            cols = list(dict.fromkeys(r.column for r, _, _ in failures if r.column))
            vals["failed_columns"] = ", ".join(cols) or None
        if "expected" in want:
            vals["expected"] = "; ".join(f"{r.column or r.name}: {r.expected}" for r, _, _ in failures) or None
        if "actual_values" in want:
            vals["actual_values"] = "; ".join(f"{r.column}={s}" for r, s, _ in failures if s is not None) or None
        if "messages" in want:
            vals["messages"] = "; ".join(dict.fromkeys(m for _, _, m in failures)) or None      # the same sentence from several rules is said once; failed_rules and details keep every rule
        if "details" in want:
            vals["details"] = json.dumps([{"rule": r.name, "column": r.column, "category": r.category, "severity": "error" if r.mandatory else "warning",
                                           "expected": r.expected, **({"actual": s} if s is not None else {}), "message": m} for r, s, m in failures],
                                         ensure_ascii=False, separators=(",", ":")) if failures else None
        return {col: vals[key] for key, col in self.meta}

    # ------------------------------------------------------------------------------ running
    def process(self, rows):
        plan, mandatory, n_mandatory, mode, groups = self.plan, self.mandatory, self.n_mandatory, self.when, self.groups
        counts, d, handling, valid_meta, blank = self.counts, self.d, self.handling, self.valid_meta, self.blank_meta
        has_meta = bool(self.meta)
        good, invalid, rejected, filtered = [], [], [], 0
        for row in rows:
            fails = None
            for i, col, fn, sees_null, null_reason, row_rule in plan:        # every enabled rule runs for every record
                if row_rule:
                    reason, value = fn(row), None
                else:
                    value = row[col]
                    reason = null_reason if value is None and not sees_null else fn(value)
                if reason is not None:
                    if fails is None:
                        fails = []
                    fails.append((i, reason, value))
            d["rows_checked"] += 1
            if fails is None:                                                # the common case: nothing to build, no copy
                d["rows_valid"] += 1
                good.append({**row, **blank} if valid_meta else row)
                continue
            d["failed_rule_total"] += len(fails)
            for i, _, _ in fails:
                counts[i] += 1
                d[f"rule_failed:{self.rules[i].name}"] += 1
            if mode == "any":
                bad = True
            elif mode == "any_mandatory":
                bad = any(mandatory[i] for i, _, _ in fails)
            elif mode == "all_mandatory":
                bad = sum(1 for i, _, _ in fails if mandatory[i]) == n_mandatory
            else:
                failed = {i for i, _, _ in fails}
                bad = any(all(g in failed for g in grp) for grp in groups)
            failures = self._failures(fails)
            if not bad:
                d["rows_valid"] += 1
                d["rows_warning"] += 1
                good.append({**row, **self._meta_values("WARNING", failures, fails)} if valid_meta else row)
                continue
            d["rows_invalid"] += 1
            if handling == "flag":
                good.append({**row, **self._meta_values("INVALID", failures, fails)})
            elif handling == "route":
                invalid.append({**row, **self._meta_values("INVALID", failures, fails)} if has_meta else row)
                d["rows_to_invalid_output"] += 1
            elif handling == "reject":
                rejected.append((row, "VALIDATION_FAILED", f"{len(fails)} validation rule(s) failed: " + "; ".join(dict.fromkeys(m for _, _, m in failures))))
            else:
                filtered += 1
        return Batch(good, rejected, filtered, ports={"invalid": invalid})

    def balanced(self, st):
        return st["rows_in"] == st["rows_out"] + st["rejected"] + st["filtered"] + self.d["rows_to_invalid_output"] \
            and self.d["rows_checked"] == self.d["rows_valid"] + self.d["rows_invalid"]


QUALITY_OPS = {c.kind: c for c in (DataValidationOp,)}
