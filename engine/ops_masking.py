"""M35: the Masking transformation (node type `masking`).

Protects sensitive columns while the data flows through a mapping. The algorithms are in engine/masking.py; this module validates the
settings, works out the output columns and datatypes, and masks the rows (row by row, nothing is buffered).

THIS IS IRREVERSIBLE MASKING, NOT ENCRYPTION. See the module text of engine/masking.py for what each mode does and does not protect.

Configuration
    rules             : [rule, ...]   one rule per column (a column may appear once)
    keep_original     : false         true: when a rule writes to a NEW output name, the original column stays in the flow as well
                                      (the original sensitive values then travel downstream: the designer warns about it)
    mode              : 'random' | 'deterministic'      random = the operating system's CSPRNG, different every run (default)
                                                        deterministic = keyed HMAC-SHA-256 pseudonymization, same value + same key = same result
    key_ref           : env:DFX_SECRET_NAME   required for 'deterministic'. A REFERENCE to a secret in the runtime environment (at least 16 characters).
    null_handling     : 'keep' | 'mask'       NULL stays NULL (default) | NULL is masked by the techniques that need no input (constant, random, null, fixed-length full)
    empty_handling    : 'keep' | 'mask'       the same for the empty string
    unknown_condition : 'mask' | 'keep'       a condition that evaluates to NULL counts as TRUE (mask, the safe default) or FALSE (keep)
    on_error          : 'reject' | 'null'     a value that cannot be masked (not an email, not a date ...): reject the row (default) or write NULL
    case_sensitive    : true                  character lists of 'character replacement' compare upper / lower case (false: ignored)

    rule = {column, enabled, technique, output, output_type, condition, <settings of the technique>, branches, otherwise}
      technique    : full | partial | char_replace | random | null | constant | format_preserving | conditional
      output       : name of the masked column (default: the column itself, replaced in place)
      output_type  : auto | string | integer | decimal | float | boolean | date | timestamp
                     auto: full / partial / character replacement give string; every other technique keeps the column's datatype
      condition    : mask only the rows where this expression is true (the other rows keep their value); any technique except 'conditional'
      conditional  : branches = [{condition, technique, <settings>}, ...] tried in order, the first true one applies;
                     otherwise = {technique, <settings>} for the rows no branch matched, or absent / null = keep the original value

Security
    * Original values never appear in messages, statistics, previews or rejects: a rejected row is written with every masked column hidden.
    * The secret of deterministic mode is only ever a reference.
    * A masked value is drawn again (up to 8 times) when it happens to equal the original.
"""
import re

from . import expression as ex
from . import masking as mk
from . import types as tp
from .ops import Batch, Op, SpecError
from .secrets import resolve_secret

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
REDACTED = "***"
NULL_MODES, EMPTY_MODES, UNKNOWN_MODES, MODES = ("keep", "mask"), ("keep", "mask"), ("mask", "keep"), ("random", "deterministic")
_RULE_KEYS = {"column", "enabled", "technique", "output", "output_type", "condition", "branches", "otherwise", "description", "datatype",
              "char", "keep_prefix", "keep_suffix", "length_mode", "fixed_length", "target", "chars", "charset", "custom_chars", "min_length",
              "max_length", "min", "max", "scale", "min_date", "max_date", "value", "format", "email_domain", "keep_domain", "date_format", "max_shift_days"}
_PARAM_KEYS = _RULE_KEYS - {"column", "enabled", "technique", "output", "output_type", "condition", "branches", "otherwise", "description", "datatype"}
_NO_INPUT_OK = ("constant", "random", "null")        # techniques that do not need the original value


def _params(cfg):
    """The settings of a technique out of a rule / branch dict. Blank strings count as 'not set'."""
    return {k: v for k, v in cfg.items() if k in _PARAM_KEYS and v is not None and v != ""}


class _Branch:
    __slots__ = ("ast", "technique", "params")

    def __init__(self, ast, technique, params):
        self.ast, self.technique, self.params = ast, technique, params


class _Rule:
    __slots__ = ("column", "out_name", "out_type", "technique", "branches", "otherwise", "label")


class MaskingOp(Op):
    kind = "masking"

    def __init__(self, node_id, config, ctx):
        super().__init__(node_id, config, ctx)
        self.rules, self.plan, self.details = [], [], {}
        self.upstream_types, self.out_type_map = {}, {}

    # ---------------------------------------------------------------- validation
    def out_fields(self, in_fields):
        c, msgs = self.config, []
        in_types = self.upstream_types if isinstance(self.upstream_types, dict) else {}
        opts = {}
        for key, allowed, default in (("null_handling", NULL_MODES, "keep"), ("empty_handling", EMPTY_MODES, "keep"),
                                      ("unknown_condition", UNKNOWN_MODES, "mask"), ("on_error", mk.ON_ERROR, "reject"), ("mode", MODES, "random")):
            opts[key] = c.get(key, default)
            if opts[key] not in allowed:
                msgs.append(f"config.{key} must be one of {', '.join(allowed)}")
        for flag in ("keep_original", "case_sensitive"):
            if flag in c and not isinstance(c[flag], bool):
                msgs.append(f"config.{flag} must be true or false")
        self.rng = mk.Randomness(None)
        if opts["mode"] == "deterministic":
            problem = mk.check_key_ref(c.get("key_ref"))
            if problem:
                msgs.append(f"deterministic masking needs a key: {problem}")
            else:
                try:
                    key = resolve_secret(c["key_ref"])
                    if len(key) < mk.MIN_KEY_CHARS:
                        msgs.append(f"the secret behind {c['key_ref']} is too short: use at least {mk.MIN_KEY_CHARS} characters")
                    else:
                        self.rng = mk.Randomness(key.encode("utf-8"))
                except ValueError as exc:
                    msgs.append(f"deterministic masking: {exc}")
        elif c.get("key_ref"):
            msgs.append("a key only applies to deterministic masking: choose mode 'deterministic' or remove the key")

        raw = c.get("rules", [])          # a node that has no rule yet: the "at least one enabled rule" message below
        if not isinstance(raw, list) or any(not isinstance(r, dict) for r in raw):
            raise SpecError([f"[{self.id}] config.rules must be a list of masking rules"] + [f"[{self.id}] {m}" for m in msgs])
        names = list(in_fields)
        seen, outs, rules = set(), {}, []
        for i, r in enumerate(raw, 1):
            col = r.get("column")
            tag = f"rule {i}" + (f" ({col})" if isinstance(col, str) and col else "")
            if r.get("enabled", True) is False:
                if not isinstance(col, str) or col not in names:
                    msgs.append(f"{tag}: column {col!r} does not exist upstream")
                continue
            if "enabled" in r and not isinstance(r["enabled"], bool):
                msgs.append(f"{tag}: enabled must be true or false")
            problems = self._compile(r, tag, names, in_types, opts, c, seen, outs)
            if isinstance(problems, _Rule):
                rules.append(problems)
            else:
                msgs += problems
        if not rules and not msgs:
            msgs.append("config.rules needs at least one enabled masking rule")
        if msgs:
            raise SpecError([f"[{self.id}] {m}" for m in msgs])

        by_col = {r.column: r for r in rules}
        out_names, plan = [], []
        keep_original = c.get("keep_original", False) is True
        for f in names:
            r = by_col.get(f)
            if r is None:
                out_names.append(f)
                plan.append(("copy", f, None))
            elif r.out_name == f:
                out_names.append(f)
                plan.append(("mask", f, r))
            else:
                if keep_original:
                    out_names.append(f)
                    plan.append(("copy", f, None))
                out_names.append(r.out_name)
                plan.append(("mask", r.out_name, r))
        dup = {n for n in out_names if out_names.count(n) > 1}
        if dup:
            raise SpecError([f"[{self.id}] output column {n!r} would exist twice: choose a different output name" for n in sorted(dup)])
        self.rules, self.plan, self.opts = rules, plan, opts
        self.out_type_map = {}
        for kind, name, r in plan:
            t = r.out_type if kind == "mask" else in_types.get(name)
            if t:
                self.out_type_map[name] = t
        self.details = {"rules": len(rules), "masked_values": 0, "kept_values": 0, "mask_errors": 0,
                        "mode": "deterministic (keyed HMAC-SHA-256)" if self.rng.deterministic else "non-deterministic (secure random)"}
        return out_names

    def _compile(self, r, tag, names, in_types, opts, c, seen, outs):
        """One enabled rule -> a _Rule, or a list of messages."""
        msgs = []
        col, tech = r.get("column"), r.get("technique")
        stray = sorted(k for k in r if k not in _RULE_KEYS)
        if stray:
            msgs.append(f"{tag}: unknown setting {', '.join(map(repr, stray))}")
        if not isinstance(col, str) or col not in names:
            return [f"{tag}: column {col!r} does not exist upstream"] + msgs
        if col in seen:
            return [f"{tag}: column {col!r} already has a rule (use the 'conditional' technique for different rules on different conditions)"]
        seen.add(col)
        if tech not in mk.TECHNIQUES:
            return [f"{tag}: technique must be one of {', '.join(mk.TECHNIQUES)}"] + msgs
        out_name = r.get("output") or col
        if not isinstance(out_name, str) or not _NAME.match(out_name):
            msgs.append(f"{tag}: output column name must be a valid name (letters, digits and underscore, not starting with a digit)")
        elif out_name != col and out_name in names:
            msgs.append(f"{tag}: output column {out_name!r} already exists upstream: choose a new name (or leave it empty to replace {col!r})")
        elif out_name in outs:
            msgs.append(f"{tag}: output column {out_name!r} is also used by another rule")
        else:
            outs[out_name] = col
        explicit = r.get("output_type") or "auto"
        if explicit != "auto" and explicit not in mk.VALUE_TYPES:
            msgs.append(f"{tag}: output datatype must be auto or one of {', '.join(mk.VALUE_TYPES)}")
            explicit = "auto"
        in_t = in_types.get(col)

        def branch(cfg, where, need_condition):
            t = cfg.get("technique")
            if t not in mk.BASE_TECHNIQUES:
                msgs.append(f"{where}: technique must be one of {', '.join(mk.BASE_TECHNIQUES)}")
                return None
            ast = None
            cond = cfg.get("condition")
            if cond not in (None, ""):
                ast = self._condition(cond, where, names, in_types, msgs)
            elif need_condition:
                msgs.append(f"{where}: a condition is required")
            p = _params(cfg)
            if c.get("case_sensitive") is False and t == "char_replace":
                p["case_sensitive"] = False
            return _Branch(ast, t, p), t, cfg

        branches, otherwise, techs = [], None, []
        if tech == "conditional":
            bl = r.get("branches")
            if not isinstance(bl, list) or not bl or any(not isinstance(b, dict) for b in bl):
                msgs.append(f"{tag}: conditional masking needs at least one branch (a condition and a technique)")
                bl = []
            for j, b in enumerate(bl, 1):
                got = branch(b, f"{tag}, branch {j}", True)
                if got:
                    branches.append(got[0])
                    techs.append(got)
            oth = r.get("otherwise")
            if isinstance(oth, dict) and oth.get("technique") not in (None, "", "keep"):
                got = branch({**oth, "condition": None}, f"{tag}, otherwise", False)
                if got:
                    otherwise = got[0]
                    techs.append(got)
            elif oth not in (None, "", "keep") and not isinstance(oth, dict):
                msgs.append(f"{tag}: otherwise must be a technique with its settings, or empty to keep the original value")
            if _params(r):
                msgs.append(f"{tag}: settings belong inside each branch of a conditional rule: {', '.join(sorted(_params(r)))}")
        else:
            got = branch(r, tag, False)
            if got:
                branches.append(got[0])
                techs.append(got)

        text_used = any(t in mk.TEXT_TECHNIQUES for _b, t, _c in techs)
        if explicit != "auto":
            out_t = explicit
        elif text_used:
            out_t = "string"
        else:
            out_t = in_t
        for b, t, cfg in techs:
            for m in mk.check_params(t, {**b.params, "technique": t}, out_t):
                msgs.append(f"{tag}{'' if tech != 'conditional' else ', ' + ('otherwise' if b is otherwise else 'branch ' + str(branches.index(b) + 1))}: {m}")
            if t in mk.TEXT_TECHNIQUES and out_t not in (None, "string"):
                if not str(b.params.get("char", mk.DEFAULT_CHAR)).isdigit():
                    msgs.append(f"{tag}: {t.replace('_', ' ')} masking writes text: use output datatype string (or a digit as masking character)")
        if msgs:
            return msgs
        rule = _Rule()
        rule.column, rule.out_name, rule.out_type, rule.technique = col, out_name, out_t, tech
        rule.branches, rule.otherwise, rule.label = branches, otherwise, f"{col}"
        return rule

    def _condition(self, text, where, names, in_types, msgs):
        try:
            ast = ex.parse(text)
        except ex.ExpressionError as exc:
            msgs.append(f"{where}: condition: {exc}")
            return None
        for f in sorted(ex.fields_in(ast) - set(names)):
            msgs.append(f"{where}: condition uses unknown field {f!r}")
        for p in sorted(ex.params_in(ast) - set(self.ctx["params"])):
            msgs.append(f"{where}: condition uses undeclared parameter ${p}")
        if not msgs:
            for m in tp.check_condition(ast, in_types, self.ctx["params"])[0]:
                msgs.append(f"{where}: condition: {m}")
        return ast

    # ---------------------------------------------------------------- execution
    def _choose(self, rule, row):
        """The branch that applies to this row, or None (keep the original value)."""
        unknown = self.opts["unknown_condition"]
        for b in rule.branches:
            if b.ast is None:
                return b
            try:
                verdict = ex.evaluate(b.ast, row, self.ctx["params"])
            except Exception:                                   # the text of an evaluation error can contain the value
                raise mk.ConditionError("the condition could not be evaluated for this row") from None
            if verdict is True or (verdict is None and unknown == "mask"):
                return b
        return rule.otherwise

    def _mask_one(self, rule, row):
        value = row[rule.column]
        branch = self._choose(rule, row)
        if branch is None:
            self.details["kept_values"] += 1
            return value
        tech, empty = branch.technique, value == "" and isinstance(value, str)
        if value is None or empty:
            handling = self.opts["null_handling" if value is None else "empty_handling"]
            if handling == "keep":
                self.details["kept_values"] += 1
                return value
            fixed_full = tech == "full" and branch.params.get("length_mode") == "fixed"
            if tech not in _NO_INPUT_OK and not fixed_full:
                self.details["kept_values"] += 1
                return value
        rng = self.rng.for_value(rule.label, value)
        out = mk.apply_changed(tech, value, branch.params, rng, rule.out_type if tech in ("random", "constant") else None)
        self.details["masked_values"] += 1
        return mk.coerce(out, rule.out_type) if out is not None else None

    def process(self, rows):
        good, rejected = [], []
        plan, on_error = self.plan, self.opts["on_error"]
        for row in rows:
            new = {}
            try:
                for kind, name, rule in plan:
                    if kind == "copy":
                        new[name] = row[name]
                        continue
                    try:
                        new[name] = self._mask_one(rule, row)
                    except mk.MaskError as exc:
                        if on_error == "null" and not isinstance(exc, mk.ConditionError):
                            self.details["mask_errors"] += 1
                            new[name] = None
                        else:
                            raise mk.MaskError(f"column {rule.column}: {exc}") from None
            except mk.MaskError as exc:
                self.details["mask_errors"] += 1
                rejected.append((self._redacted(row), "MASK_ERROR", str(exc)))
                continue
            except Exception as exc:                            # never put the exception text (it may hold the value) into a message
                self.details["mask_errors"] += 1
                rejected.append((self._redacted(row), "MASK_ERROR", f"unexpected {type(exc).__name__} while masking (details withheld to protect the value)"))
                continue
            good.append(new)
        return Batch(good, rejected, 0)

    def _redacted(self, row):
        hidden = {r.column for r in self.rules}
        return {k: (REDACTED if k in hidden else v) for k, v in row.items()}


MASKING_OPS = {"masking": MaskingOp}
