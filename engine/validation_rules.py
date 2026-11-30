"""Rule library for the Data Validation transformation (engine/ops_quality.py).

A rule is one JSON object in config.rules. This module turns it into a small checking function once, when the mapping
is validated, so running a row is just a call per rule: no parsing, no regex compiling and no lookups per row.

Rule types (category in brackets)
    data_type          [Data type]     the value is (or can be converted to) integer, decimal, date, ...
    null_check         [Null / empty]  NULL, empty text and whitespace-only text are told apart
    range              [Range]         minimum and maximum, each inclusive or exclusive (numbers, dates, timestamps)
    comparison         [Range]         one condition: > >= < <= = <>
    numeric_precision  [Range]         total digits (precision) and digits after the point (scale)
    length             [Format]        number of characters
    format             [Format]        email, phone, postal code, URL, UUID, IP address, date, timestamp, ...
    regex              [Format]        your own regular expression (restricted, see below)
    allowed_values     [Format]        a list of accepted (or forbidden) values
    expression         [Business rule] any DataFlowX expression over one or several columns

Every checking function returns None when the value passes, otherwise a SHORT reason ("is not a valid integer").
Reasons never contain the value itself: that is what keeps data out of messages and logs unless the mapping asks for it.

Regular expressions: the expression language has no regex because Python cannot interrupt a pattern that backtracks
forever, and one bad pattern would freeze the server. Here regex is allowed with three guards that together make a
runaway impossible in practice: (1) a static check refuses the patterns that can backtrack exponentially (nested or
overlapping repeats, back references, look-around) and limits how many open-ended repeats a pattern may have;
(2) only values up to MAX_TEXT characters are matched, longer values fail the rule; (3) the pattern is limited to
MAX_PATTERN characters. The built-in formats do not use user patterns at all.
"""
import ipaddress
import math
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from . import expression as ex
from .ops import TYPES, cast_value

try:                                    # Python 3.11+ keeps the regex parser private; older versions expose sre_parse
    from re import _constants as _sc, _parser as _sp
except ImportError:                     # pragma: no cover
    import sre_constants as _sc, sre_parse as _sp

MAX_TEXT = 512            # longest value matched against a pattern or a text format
MAX_URL = 2048
MAX_NUMBER_TEXT = 200     # longest text read as a number
MAX_PATTERN = 300
MAX_ALLOWED_VALUES = 10_000
RULE_TYPES = ("data_type", "null_check", "range", "comparison", "numeric_precision", "length", "format", "regex", "allowed_values", "expression")
CATEGORIES = {"data_type": "Data type", "null_check": "Null and empty", "range": "Range and numeric", "comparison": "Range and numeric",
              "numeric_precision": "Range and numeric", "length": "Format and pattern", "format": "Format and pattern", "regex": "Format and pattern",
              "allowed_values": "Format and pattern", "expression": "Business rule"}
FORMATS = ("email", "phone", "postal_code", "url", "uuid", "ip_address", "alpha", "alphanumeric", "digits", "date", "timestamp")
POSTAL_COUNTRIES = {
    "any": r"[A-Za-z0-9][A-Za-z0-9 -]{1,8}[A-Za-z0-9]", "US": r"[0-9]{5}(?:-[0-9]{4})?", "CA": r"[A-Za-z][0-9][A-Za-z][ -]?[0-9][A-Za-z][0-9]",
    "UK": r"[A-Za-z]{1,2}[0-9][A-Za-z0-9]? ?[0-9][A-Za-z]{2}", "IN": r"[1-9][0-9]{2} ?[0-9]{3}", "DE": r"[0-9]{5}", "FR": r"[0-9]{5}",
    "AU": r"[0-9]{4}", "NL": r"[1-9][0-9]{3} ?[A-Za-z]{2}", "JP": r"[0-9]{3}-?[0-9]{4}", "BR": r"[0-9]{5}-?[0-9]{3}",
}
_POSTAL = {k: re.compile(v) for k, v in POSTAL_COUNTRIES.items()}
_INT_RE = re.compile(r"[+-]?[0-9]+")
_DEC_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LOCAL_OK = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!#$%&'*+/=?^_`{|}~.-")
_LABEL_OK = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-")
_PHONE_SEPARATORS = str.maketrans("", "", " -.()")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_TO_DATE, _TO_TS, _IS_DATE = ex.FUNCTIONS["TO_DATE"][3], ex.FUNCTIONS["TO_TIMESTAMP"][3], ex.FUNCTIONS["IS_DATE"][3]


class RuleError(Exception):
    """One rule is misconfigured. Carries every message found for it."""

    def __init__(self, messages):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("; ".join(self.messages))


class Rule:
    """A compiled rule. Fields:
    fn(value) -> None | reason    (row_rule: fn(row))     sees_null: fn also receives NULL     null_reason: result for NULL when it is not passed on
    """
    __slots__ = ("name", "description", "type", "category", "column", "enabled", "mandatory", "sensitive", "message", "expected", "fn", "row_rule", "sees_null", "null_reason")


# ---------------------------------------------------------------------------------------------- value helpers
def kind_name(v):
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, (float, Decimal)):
        return "decimal"
    if isinstance(v, datetime):
        return "timestamp"
    if isinstance(v, date):
        return "date"
    if isinstance(v, str):
        return "text"
    return type(v).__name__


def to_decimal(v):
    """A finite Decimal for a number or for text that reads as one; None otherwise (booleans are not numbers)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(repr(v)) if math.isfinite(v) else None
    if isinstance(v, str):
        t = v.strip()
        if len(t) > MAX_NUMBER_TEXT or not _DEC_RE.fullmatch(t):
            return None
        try:
            d = Decimal(t)
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def _temporal(v, kind, fmt=None):
    """A date or a naive timestamp (UTC when it had a zone) for a value of that kind or text in ISO / the given format; None if impossible."""
    try:
        if kind == "date":
            if isinstance(v, datetime):
                return v.date()
            if isinstance(v, date):
                return v
            if isinstance(v, str):
                t = v.strip()
                if len(t) > MAX_TEXT:
                    return None
                return _TO_DATE(t, fmt) if fmt else date.fromisoformat(t)
            return None
        if isinstance(v, datetime):
            return v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v
        if isinstance(v, date):
            return datetime(v.year, v.month, v.day)
        if isinstance(v, str):
            t = v.strip()
            if len(t) > MAX_TEXT:
                return None
            r = _TO_TS(t, fmt) if fmt else _TO_TS(t)
            return r.astimezone(timezone.utc).replace(tzinfo=None) if r.tzinfo else r
    except (ex.EvalError, ValueError, OverflowError):
        return None
    return None


def _fmt_decimal(d):
    return format(d.normalize(), "f") if d.is_finite() else str(d)


def _is_blank(v):
    return isinstance(v, str) and v.strip() == ""


def _text(v):
    return v if isinstance(v, str) else ex.to_text(v)


# ---------------------------------------------------------------------------------------------- regex safety
def _repeat_info(av):
    lo, hi, body = av
    return lo, (None if hi == _sc.MAXREPEAT else hi), body


def _walk(sub):
    """Every (op, argument) in a parsed pattern, depth first."""
    for op, av in sub:
        yield op, av
        if op in (_sc.MAX_REPEAT, _sc.MIN_REPEAT) or op == getattr(_sc, "POSSESSIVE_REPEAT", None):
            yield from _walk(av[2])
        elif op == _sc.SUBPATTERN:
            yield from _walk(av[3])
        elif op == _sc.BRANCH:
            for b in av[1]:
                yield from _walk(b)
        elif op == getattr(_sc, "ATOMIC_GROUP", None):
            yield from _walk(av)


def _first_chars(sub):
    """The set of characters a (sub)pattern can start with, or None when that cannot be told cheaply."""
    data = list(sub)
    if not data:
        return None
    op, av = data[0]
    if op == _sc.LITERAL:
        return {av}
    if op == _sc.IN:
        out = set()
        for o, a in av:
            if o == _sc.LITERAL:
                out.add(a)
            elif o == _sc.RANGE and a[1] - a[0] <= 256:
                out.update(range(a[0], a[1] + 1))
            else:
                return None
        return out
    if op == _sc.SUBPATTERN:
        return _first_chars(av[3])
    if op == _sc.BRANCH:
        out = set()
        for b in av[1]:
            s = _first_chars(b)
            if s is None:
                return None
            out |= s
        return out
    if op in (_sc.MAX_REPEAT, _sc.MIN_REPEAT) and av[0] >= 1:
        return _first_chars(av[2])
    return None


def regex_problems(pattern, ignore_case=False, full_match=True):
    """Why this pattern is refused (a list of messages; empty when it is allowed)."""
    if not isinstance(pattern, str) or not pattern:
        return ["pattern is empty"]
    if len(pattern) > MAX_PATTERN:
        return [f"pattern is longer than {MAX_PATTERN} characters"]
    try:
        re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        tree = _sp.parse(pattern, re.IGNORECASE if ignore_case else 0)
    except (re.error, RecursionError, OverflowError) as exc:
        return [f"not a valid regular expression ({exc})"]
    problems, unbounded = [], 0
    for op, av in _walk(tree):
        if op in (_sc.GROUPREF, getattr(_sc, "GROUPREF_EXISTS", None)):
            problems.append("back references are not allowed")
        elif op in (_sc.ASSERT, _sc.ASSERT_NOT):
            problems.append("look-ahead and look-behind are not allowed")
        elif op in (_sc.MAX_REPEAT, _sc.MIN_REPEAT) or op == getattr(_sc, "POSSESSIVE_REPEAT", None):
            lo, hi, body = _repeat_info(av)
            if hi is None or hi > 1000:
                unbounded += 1
            if hi is None or hi > 1:
                inner = [(o, a) for o, a in _walk(body)]
                variable = [a for o, a in inner if o in (_sc.MAX_REPEAT, _sc.MIN_REPEAT) and a[0] != a[1]]
                if variable:
                    problems.append("a repeated group contains another variable repeat, which can take forever on some text (for example (a+)+): use a built-in format, or simplify the pattern")
                branches = [a[1] for o, a in inner if o == _sc.BRANCH]
                for options in branches:
                    firsts = [_first_chars(b) for b in options]
                    seen, clash = set(), False
                    for f in firsts:
                        if f is None or seen & f:
                            clash = True
                            break
                        seen |= f
                    if clash:
                        problems.append("a repeated group has alternatives that can start with the same character (for example (a|ab)+), which can take forever on some text")
    allowed = 2 if full_match else 1
    if unbounded > allowed:
        problems.append(f"too many open-ended repeats (*, + or {{n,}}): {unbounded} found, at most {allowed} allowed{'' if full_match else ' when the pattern only has to appear somewhere in the value'}")
    return sorted(set(problems))


# ---------------------------------------------------------------------------------------------- builders
# Each builder(cfg, bctx, msgs) returns (fn, expected_text, sees_null, row_rule) or None after adding messages to msgs.
def _need_one_of(cfg, key, options, msgs, default=None):
    v = cfg.get(key, default)
    if v not in options:
        msgs.append(f"{key} must be one of {', '.join(map(str, options))}")
        return None
    return v


def _flag(cfg, key, default, msgs):
    v = cfg.get(key, default)
    if not isinstance(v, bool):
        msgs.append(f"{key} must be true or false")
        return default
    return v


def _data_type(cfg, bctx, msgs):
    typ = _need_one_of(cfg, "expected", TYPES, msgs)
    check = _need_one_of(cfg, "check", ("convertible", "strict"), msgs, "convertible")
    fmt = cfg.get("format")
    if fmt is not None and (typ not in ("date", "timestamp") or check != "convertible"):
        msgs.append("format only applies to expected 'date' or 'timestamp' with check 'convertible'")
    elif fmt is not None and (not isinstance(fmt, str) or not fmt.strip()):
        msgs.append("format must be text such as 'DD/MM/YYYY'")
    if not typ or not check or msgs:
        return None
    strict, fmt = check == "strict", (fmt or None)
    why = {"string": "is not text", "integer": "is not a valid whole number", "decimal": "is not a valid number", "float": "is not a valid number",
           "boolean": "is not a valid boolean (true/false, yes/no, 1/0)", "date": "is not a valid date", "timestamp": "is not a valid timestamp"}[typ]
    if strict:
        why = f"is not of datatype {typ}"

    def whole(v):
        if isinstance(v, bool):
            return False
        if isinstance(v, int):
            return True
        if isinstance(v, (float, Decimal)):
            return math.isfinite(v) and v == int(v)
        return isinstance(v, str) and len(v) <= MAX_NUMBER_TEXT and _INT_RE.fullmatch(v.strip()) is not None

    def boolean(v):
        if isinstance(v, bool):
            return True
        if isinstance(v, int):
            return v in (0, 1)
        if isinstance(v, str):
            try:
                cast_value(v, "boolean")
                return True
            except ValueError:
                return False
        return False

    def date_ok(v):
        if isinstance(v, str) and fmt:
            return len(v) <= MAX_TEXT and _IS_DATE(v.strip(), fmt) is True
        return _temporal(v, "date") is not None

    checks = {
        ("string", False): lambda v: True,
        ("string", True): lambda v: isinstance(v, str),
        ("integer", False): whole,
        ("integer", True): lambda v: isinstance(v, int) and not isinstance(v, bool),
        ("decimal", False): lambda v: to_decimal(v) is not None,
        ("decimal", True): lambda v: (isinstance(v, Decimal) and v.is_finite()) or (isinstance(v, float) and math.isfinite(v)),
        ("float", False): lambda v: to_decimal(v) is not None and (not isinstance(v, str) or math.isfinite(float(v.strip()))),
        ("float", True): lambda v: isinstance(v, float) and math.isfinite(v),
        ("boolean", False): boolean,
        ("boolean", True): lambda v: isinstance(v, bool),
        ("date", False): date_ok,
        ("date", True): lambda v: isinstance(v, date) and not isinstance(v, datetime),
        ("timestamp", False): lambda v: _temporal(v, "timestamp", fmt) is not None,
        ("timestamp", True): lambda v: isinstance(v, datetime),
    }
    ok = checks[(typ, strict)]
    expected = f"{typ}{f' ({fmt})' if fmt else ''}{' (exact datatype)' if strict else ''}"
    return (lambda v: None if ok(v) else why), expected, False, False


def _null_check(cfg, bctx, msgs):
    expect = _need_one_of(cfg, "expect", ("present", "absent"), msgs, "present")
    missing = cfg.get("missing", ["null", "empty", "blank"])
    if not isinstance(missing, list) or not missing or any(m not in ("null", "empty", "blank") for m in missing):
        msgs.append("missing must be a list made of 'null', 'empty' (zero characters) and 'blank' (only spaces)")
        return None
    if not expect or msgs:
        return None
    miss_null, miss_empty, miss_blank = "null" in missing, "empty" in missing, "blank" in missing

    def kind(v):
        """'null', 'empty', 'blank' (spaces only) when that kind counts as missing, otherwise None."""
        if v is None:
            return "null" if miss_null else None
        if isinstance(v, str):
            if v == "":
                return "empty" if miss_empty else None
            if v.strip() == "":
                return "blank" if miss_blank else None
        return None

    names = " or ".join({"null": "NULL", "empty": "empty text", "blank": "spaces only"}[m] for m in ("null", "empty", "blank") if m in missing)
    said = {"null": "is NULL, but a value is required", "empty": "is empty, but a value is required", "blank": "contains only spaces, but a value is required"}
    if expect == "present":
        return (lambda v: said[k] if (k := kind(v)) else None), f"a value (not {names})", True, False
    return (lambda v: None if kind(v) else "must be empty but has a value"), f"empty ({names})", True, False


def _bound(raw, kind, fmt, label, msgs):
    try:
        if kind == "number":
            d = to_decimal(raw) if not isinstance(raw, str) or raw.strip() else None
            if d is None:
                raise ValueError
            return d
        v = _temporal(raw, kind, fmt)
        if v is None:
            raise ValueError
        return v
    except ValueError:
        msgs.append(f"{label} {raw!r} is not a valid {kind}")
        return None


def _comparable(kind, fmt):
    if kind == "number":
        return to_decimal
    return lambda v: _temporal(v, kind, fmt)


def _bound_text(b):
    return _fmt_decimal(b) if isinstance(b, Decimal) else (b.isoformat(sep=" ") if isinstance(b, datetime) else b.isoformat())


def _range(cfg, bctx, msgs):
    kind = _need_one_of(cfg, "value_type", ("number", "date", "timestamp"), msgs, "number")
    fmt = cfg.get("date_format")
    lo_in, hi_in = _flag(cfg, "min_inclusive", True, msgs), _flag(cfg, "max_inclusive", True, msgs)
    if cfg.get("min") is None and cfg.get("max") is None:
        msgs.append("give a min, a max, or both")
    if not kind:
        return None
    lo = _bound(cfg["min"], kind, fmt, "min", msgs) if cfg.get("min") is not None else None
    hi = _bound(cfg["max"], kind, fmt, "max", msgs) if cfg.get("max") is not None else None
    if lo is not None and hi is not None and (lo > hi or (lo == hi and not (lo_in and hi_in))):
        msgs.append("min is above max: no value can pass" if lo > hi else "min equals max but one of them is exclusive: no value can pass")
    if msgs:
        return None
    conv, noun = _comparable(kind, fmt), {"number": "number", "date": "date", "timestamp": "timestamp"}[kind]

    def fn(v):
        c = conv(v)
        if c is None:
            return f"is not a valid {noun}"
        if lo is not None and (c < lo or (c == lo and not lo_in)):
            return f"is below the minimum {_bound_text(lo)}" if lo_in else f"must be greater than {_bound_text(lo)}"
        if hi is not None and (c > hi or (c == hi and not hi_in)):
            return f"is above the maximum {_bound_text(hi)}" if hi_in else f"must be less than {_bound_text(hi)}"
        return None

    parts = ([f"{'>=' if lo_in else '>'} {_bound_text(lo)}"] if lo is not None else []) + ([f"{'<=' if hi_in else '<'} {_bound_text(hi)}"] if hi is not None else [])
    return fn, " and ".join(parts), False, False


_OPERATORS = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, "=": lambda a, b: a == b, "<>": lambda a, b: a != b}


def _comparison(cfg, bctx, msgs):
    kind = _need_one_of(cfg, "value_type", ("number", "date", "timestamp"), msgs, "number")
    op = _need_one_of(cfg, "operator", tuple(_OPERATORS), msgs)
    fmt = cfg.get("date_format")
    if cfg.get("value") is None:
        msgs.append("value is required")
    if not kind or not op or msgs:
        return None
    target = _bound(cfg["value"], kind, fmt, "value", msgs)
    if target is None:
        return None
    conv, test = _comparable(kind, fmt), _OPERATORS[op]
    text = f"{op} {_bound_text(target)}"
    noun = {"number": "number", "date": "date", "timestamp": "timestamp"}[kind]

    def fn(v):
        c = conv(v)
        if c is None:
            return f"is not a valid {noun}"
        return None if test(c, target) else f"does not satisfy: {text}"

    return fn, text, False, False


def _int_param(cfg, key, low, high, msgs):
    v = cfg.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        msgs.append(f"{key} must be a whole number from {low} to {high}")
        return None
    return v


def _numeric_precision(cfg, bctx, msgs):
    precision, scale = _int_param(cfg, "precision", 1, 1000, msgs), _int_param(cfg, "scale", 0, 1000, msgs)
    trim = _flag(cfg, "ignore_trailing_zeros", True, msgs)
    if precision is None and scale is None:
        msgs.append("give a precision (total digits), a scale (digits after the point), or both")
    if precision is not None and scale is not None and scale > precision:
        msgs.append("scale cannot be larger than precision")
    if msgs:
        return None

    def fn(v):
        d = to_decimal(v)
        if d is None:
            return "is not a valid number"
        t = (d.normalize() if trim else d).as_tuple()
        digits, exp = len(t.digits), t.exponent
        frac = max(-exp, 0)
        whole = max(digits + exp, 0) if exp < 0 else digits + exp
        if scale is not None and frac > scale:
            return f"has more than {scale} digit(s) after the decimal point"
        if precision is not None:
            allowed_whole = precision - (scale if scale is not None else 0)
            if scale is not None and whole > allowed_whole:
                return f"has more than {allowed_whole} digit(s) before the decimal point (precision {precision}, scale {scale})"
            if scale is None and whole + frac > precision:
                return f"has more than {precision} digits in total"
        return None

    bits = ([f"precision <= {precision}"] if precision is not None else []) + ([f"scale <= {scale}"] if scale is not None else [])
    return fn, ", ".join(bits), False, False


def _length(cfg, bctx, msgs):
    lo, hi = _int_param(cfg, "min_length", 0, 10_000_000, msgs), _int_param(cfg, "max_length", 0, 10_000_000, msgs)
    if lo is None and hi is None and not msgs:
        msgs.append("give min_length, max_length, or both")
    if lo is not None and hi is not None and lo > hi:
        msgs.append("min_length is above max_length")
    trim = _flag(cfg, "trim", False, msgs)
    if msgs:
        return None

    def fn(v):
        s = _text(v)
        n = len(s.strip() if trim else s)
        if lo is not None and n < lo:
            return f"is shorter than {lo} character(s)"
        if hi is not None and n > hi:
            return f"is longer than {hi} character(s)"
        return None

    bits = ([f"at least {lo}"] if lo is not None else []) + ([f"at most {hi}"] if hi is not None else [])
    return fn, "length " + " and ".join(bits), False, False


def _email_ok(s):
    if len(s) > 254 or not s.isascii() or s.count("@") != 1:
        return False
    local, domain = s.split("@")
    if not local or len(local) > 64 or local[0] == "." or local[-1] == "." or ".." in local or not set(local) <= _LOCAL_OK:
        return False
    labels = domain.split(".")
    if len(labels) < 2:
        return False
    for lab in labels:
        if not 1 <= len(lab) <= 63 or lab[0] == "-" or lab[-1] == "-" or not set(lab) <= _LABEL_OK:
            return False
    return len(labels[-1]) >= 2 and not labels[-1].isdigit()


def _phone_ok(s):
    t = s.strip()
    plus = t.startswith("+")
    digits = (t[1:] if plus else t).translate(_PHONE_SEPARATORS)
    return digits.isascii() and digits.isdigit() and 7 <= len(digits) <= 15


def _url_ok(s):
    if len(s) > MAX_URL or any(ch.isspace() for ch in s):
        return False
    try:
        u = urlsplit(s)
        return u.scheme in ("http", "https", "ftp") and bool(u.hostname)
    except ValueError:
        return False


def _ip_ok(s):
    try:
        ipaddress.ip_address(s.strip())
        return True
    except ValueError:
        return False


def _format(cfg, bctx, msgs):
    fmt = _need_one_of(cfg, "format", FORMATS, msgs)
    country = cfg.get("country", "any")
    date_format = cfg.get("date_format")
    if fmt == "postal_code" and country not in _POSTAL:
        msgs.append(f"country must be one of {', '.join(POSTAL_COUNTRIES)}")
    elif fmt != "postal_code" and "country" in cfg:
        msgs.append("country only applies to format 'postal_code'")
    if date_format is not None and (fmt not in ("date", "timestamp") or not isinstance(date_format, str) or not date_format.strip()):
        msgs.append("date_format only applies to format 'date' or 'timestamp' and must be text such as 'DD/MM/YYYY'")
    if not fmt or msgs:
        return None
    label = {"email": "an email address", "phone": "a phone number", "postal_code": "a postal code", "url": "a URL", "uuid": "a UUID", "ip_address": "an IP address",
             "alpha": "letters only", "alphanumeric": "letters and digits only", "digits": "digits only", "date": "a date", "timestamp": "a timestamp"}[fmt]
    if fmt in ("date", "timestamp"):
        df = date_format or None

        def fn(v):
            return None if _temporal(v, fmt, df) is not None else f"is not {label}" + (f" in the layout {df}" if df else "")

        return fn, fmt + (f" ({df})" if df else " (ISO)"), False, False
    if fmt == "postal_code":
        pat = _POSTAL[country]
        test, limit = (lambda s: pat.fullmatch(s.strip()) is not None), MAX_TEXT
        label = f"a postal code{'' if country == 'any' else ' for ' + country}"
    else:
        test = {"email": _email_ok, "phone": _phone_ok, "url": _url_ok, "ip_address": _ip_ok,
                "uuid": lambda s: _UUID_RE.fullmatch(s.strip()) is not None,
                "alpha": lambda s: s.isalpha(), "alphanumeric": lambda s: s.isalnum(), "digits": lambda s: s.isascii() and s.isdigit()}[fmt]
        limit = MAX_URL if fmt == "url" else MAX_TEXT

    def fn(v):
        s = _text(v)
        if len(s) > limit:
            return f"is longer than {limit} characters, too long to check"
        return None if test(s) else f"is not {label}"

    return fn, fmt + (f" ({country})" if fmt == "postal_code" and country != "any" else ""), False, False


def _regex(cfg, bctx, msgs):
    pattern = cfg.get("pattern")
    case = _flag(cfg, "case_sensitive", True, msgs)
    mode = _need_one_of(cfg, "match", ("full", "contains"), msgs, "full")
    negate = _flag(cfg, "negate", False, msgs)
    if not mode:
        return None
    problems = regex_problems(pattern, not case, mode == "full")
    msgs.extend(problems)
    if msgs:
        return None
    rx = re.compile(pattern, 0 if case else re.IGNORECASE)
    test = rx.fullmatch if mode == "full" else rx.search

    def fn(v):
        s = _text(v)
        if len(s) > MAX_TEXT:
            return f"is longer than {MAX_TEXT} characters, too long to check against a pattern"
        hit = test(s) is not None
        if hit == negate:
            return "matches a pattern that is not allowed" if negate else "does not match the required pattern"
        return None

    shown = pattern if len(pattern) <= 80 else pattern[:79] + "…"
    return fn, f"{'must not match' if negate else 'matches'} {shown}" + ("" if mode == "full" else " (anywhere in the value)"), False, False


def _allowed_values(cfg, bctx, msgs):
    values = cfg.get("values")
    case = _flag(cfg, "case_sensitive", True, msgs)
    negate = _flag(cfg, "negate", False, msgs)
    if not isinstance(values, list) or not values:
        msgs.append("values must be a non-empty list")
    elif len(values) > MAX_ALLOWED_VALUES:
        msgs.append(f"values may hold at most {MAX_ALLOWED_VALUES} entries")
    elif any(v is None or isinstance(v, (list, dict)) for v in values):
        msgs.append("values may only hold text, numbers and true/false")
    if msgs:
        return None
    norm = (lambda s: s) if case else (lambda s: s.casefold())
    allowed = {norm(ex.to_text(v)) for v in values}

    def fn(v):
        inside = norm(_text(v)) in allowed
        if inside == negate:
            return "is a value that is not allowed" if negate else "is not one of the allowed values"
        return None

    shown = ", ".join(ex.to_text(v) for v in values[:5]) + (f" … ({len(values)} values)" if len(values) > 5 else "")
    return fn, f"{'none of' if negate else 'one of'}: {shown}", False, False


def _expression(cfg, bctx, msgs):
    text = cfg.get("expression")
    on_null = cfg.get("on_null", "fail")
    if on_null not in ("pass", "fail"):
        msgs.append("on_null must be 'pass' or 'fail'")
    try:
        ast = ex.parse(text)
    except ex.ExpressionError as exc:
        msgs.append(f"expression: {exc}")
        return None
    msgs += [f"expression uses unknown field {f!r}" for f in sorted(ex.fields_in(ast) - set(bctx["fields"]))]
    msgs += [f"expression uses undeclared parameter ${p}" for p in sorted(ex.params_in(ast) - set(bctx["params"]))]
    if msgs:
        return None
    params, evaluate, EvalError = bctx["params"], ex.evaluate, ex.EvalError
    passes_unknown = on_null == "pass"

    def fn(row):
        try:
            r = evaluate(ast, row, params)
        except EvalError:
            return "the condition could not be evaluated for this record (incompatible or invalid values)"
        if r is True:
            return None
        if r is False:
            return "the condition is not met"
        if r is None:
            return None if passes_unknown else "the condition could not be decided because a value it needs is NULL"
        return "the expression did not give TRUE or FALSE"

    bctx["expression_fields"] = sorted(ex.fields_in(ast))
    shown = text.strip() if len(text.strip()) <= 120 else text.strip()[:119] + "…"
    return fn, shown, True, True


BUILDERS = {"data_type": _data_type, "null_check": _null_check, "range": _range, "comparison": _comparison, "numeric_precision": _numeric_precision,
            "length": _length, "format": _format, "regex": _regex, "allowed_values": _allowed_values, "expression": _expression}
COMMON_KEYS = {"name", "description", "enabled", "mandatory", "message", "sensitive", "type", "column"}
TYPE_KEYS = {
    "data_type": {"expected", "check", "format", "on_null"}, "null_check": {"expect", "missing"},
    "range": {"min", "max", "min_inclusive", "max_inclusive", "value_type", "date_format", "on_null"},
    "comparison": {"operator", "value", "value_type", "date_format", "on_null"}, "numeric_precision": {"precision", "scale", "ignore_trailing_zeros", "on_null"},
    "length": {"min_length", "max_length", "trim", "on_null"}, "format": {"format", "country", "date_format", "on_null"},
    "regex": {"pattern", "case_sensitive", "match", "negate", "on_null"}, "allowed_values": {"values", "case_sensitive", "negate", "on_null"},
    "expression": {"expression", "on_null"},
}


def compile_rule(cfg, fields, params):
    """Turn one rule configuration into a Rule. Raises RuleError listing every problem with it."""
    if not isinstance(cfg, dict):
        raise RuleError("a rule must be an object with a name, a type and its settings")
    msgs = []
    name = cfg.get("name")
    if not isinstance(name, str) or not name.strip():
        msgs.append("every rule needs a name")
    elif len(name) > 100 or any(ord(ch) < 32 for ch in name):
        msgs.append("the rule name must be at most 100 characters on one line")
    typ = cfg.get("type")
    if typ not in RULE_TYPES:
        msgs.append(f"type must be one of {', '.join(RULE_TYPES)}")
        raise RuleError(msgs)
    unknown = sorted(set(cfg) - COMMON_KEYS - TYPE_KEYS[typ])
    if unknown:
        msgs.append(f"unknown setting(s) for a {typ} rule: {', '.join(unknown)}")
    for flag in ("enabled", "mandatory", "sensitive"):
        if flag in cfg and not isinstance(cfg[flag], bool):
            msgs.append(f"{flag} must be true or false")
    for text_key in ("description", "message"):
        if cfg.get(text_key) is not None and not isinstance(cfg[text_key], str):
            msgs.append(f"{text_key} must be text")
    column = cfg.get("column")
    if typ == "expression":
        if column is not None and column != "" and column not in fields:
            msgs.append(f"column {column!r} does not exist upstream")
    elif not isinstance(column, str) or not column:
        msgs.append("choose the column this rule checks")
    elif column not in fields:
        msgs.append(f"column {column!r} does not exist upstream")
    on_null = cfg.get("on_null", "pass")
    if typ not in ("null_check", "expression") and on_null not in ("pass", "fail"):
        msgs.append("on_null must be 'pass' (a NULL value is not judged by this rule) or 'fail'")
    bctx = {"fields": fields, "params": params}
    built = BUILDERS[typ](cfg, bctx, msgs)
    if msgs or built is None:
        raise RuleError(msgs or ["the rule is not valid"])
    fn, expected, sees_null, row_rule = built
    r = Rule()
    r.name, r.description, r.type, r.category = name.strip(), cfg.get("description") or "", typ, CATEGORIES[typ]
    r.enabled, r.mandatory, r.sensitive, r.message = cfg.get("enabled", True), cfg.get("mandatory", True), cfg.get("sensitive", False), cfg.get("message") or ""
    r.column = column or None
    if typ == "expression" and not r.column:
        r.column = ", ".join(bctx.get("expression_fields", [])) or None   # the columns the condition reads; only used to say where it failed
    r.expected, r.fn, r.row_rule, r.sees_null = (expected[:200]), fn, row_rule, sees_null
    r.null_reason = None if on_null == "pass" else "is NULL"
    if typ == "expression":
        r.null_reason = None
    return r
