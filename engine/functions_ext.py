"""The extended function library for expressions (strings, math, dates, conversion, checks, encoding, errors).

Every function is registered with documentation AND a worked example whose result is checked by the test suite,
so the list shown in the designer can never drift from what the engine does.

Deliberately NOT included (and why):
  * regular expressions (REG_MATCH, REG_REPLACE ...): Python's regex engine cannot be interrupted, so one malicious
    pattern could freeze the whole server. They come back once runs execute in isolated worker processes with time limits.
  * LOOKUP and the aggregate / analytic functions: lookups have their own transformation; aggregates belong to the Aggregator.
  * functions that keep state between rows (running variables, SETVARIABLE ...): see the design notes on variable ports.
"""
import base64
import calendar
import hashlib
import math
import zlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN

from . import expression as ex
from . import hashing

EvalError = ex.EvalError
_text = ex.to_text


class AbortRun(Exception):
    """Raised by ABORT(): stops the whole run (not just one row)."""


# ----------------------------------------------------------------------------- helpers
def _str(v, fname):
    return ex._need(v, "str", fname)


def _num(v, fname):
    return ex._need(v, "number", fname)


def _int(v, fname):
    n = _num(v, fname)
    if isinstance(n, float) and not n.is_integer():
        raise EvalError(f"{fname}: expected a whole number, got {v!r}")
    return int(n)


def _fl(v, fname):
    return float(_num(v, fname))


def _moment(v, fname):
    """A date or timestamp as a datetime (a plain date means midnight)."""
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    raise EvalError(f"{fname} needs a date or timestamp, got {v!r}")


def _same_kind(original, result):
    """Give back a date when a date went in, a timestamp when a timestamp went in."""
    return result if isinstance(original, datetime) else result.date()


# ----------------------------------------------------------------------------- strings
def _initcap(s):
    s = _str(s, "INITCAP")
    return "".join(c.upper() if i == 0 or s[i - 1].isspace() else c.lower() for i, c in enumerate(s))


def _rpad(s, n, pad=" "):
    s = _text(s)
    if not pad:
        raise EvalError("RPAD pad string is empty")
    n = int(n)
    return s[:n] if len(s) >= n else s + (pad * n)[: n - len(s)]


def _instr(s, search, start=1, occurrence=1):
    s, search, start, occurrence = _str(s, "INSTR"), _str(search, "INSTR"), int(start), int(occurrence)
    if start < 1 or occurrence < 1:
        raise EvalError("INSTR: start and occurrence must be 1 or more")
    pos = start - 1
    for _ in range(occurrence):
        pos = s.find(search, pos)
        if pos < 0:
            return 0
        found, pos = pos, pos + max(len(search), 1)
    return found + 1


def _left(s, n):
    n = int(n)
    if n < 0:
        raise EvalError("LEFT: the length cannot be negative")
    return _str(s, "LEFT")[:n]


def _right(s, n):
    n = int(n)
    if n < 0:
        raise EvalError("RIGHT: the length cannot be negative")
    s = _str(s, "RIGHT")
    return s[len(s) - n:] if n else ""


def _repeat(s, n):
    s, n = _text(s), int(n)
    if n < 0 or len(s) * n > 1_000_000:
        raise EvalError("REPEAT: the result would be negative or longer than 1,000,000 characters")
    return s * n


def _chr(code):
    code = int(code)
    if not (0 <= code <= 0x10FFFF) or 0xD800 <= code <= 0xDFFF:
        raise EvalError(f"CHR: {code} is not a valid character code")
    return chr(code)


def _ascii(s):
    s = _str(s, "ASCII")
    return ord(s[0]) if s else None


def _like(s, pattern):
    """SQL LIKE: % is any run of characters, _ is exactly one. Case sensitive. Linear-time matching (no backtracking blow-up)."""
    s, p = _str(s, "LIKE"), _str(pattern, "LIKE")
    if len(s) > 100_000 or len(p) > 1_000:
        raise EvalError("LIKE: text or pattern is too long")
    i = j = 0
    star, mark = -1, 0
    while i < len(s):
        if j < len(p) and (p[j] == "_" or p[j] == s[i]) and p[j] != "%":
            i += 1
            j += 1
        elif j < len(p) and p[j] == "%":
            star, mark = j, i
            j += 1
        elif star >= 0:
            j, mark = star + 1, mark + 1
            i = mark
        else:
            return False
    while j < len(p) and p[j] == "%":
        j += 1
    return j == len(p)


def _soundex(s):
    s = "".join(c for c in _str(s, "SOUNDEX").upper() if c.isalpha() and c.isascii())
    if not s:
        return ""
    codes = {**dict.fromkeys("BFPV", "1"), **dict.fromkeys("CGJKQSXZ", "2"), **dict.fromkeys("DT", "3"), "L": "4", **dict.fromkeys("MN", "5"), "R": "6"}
    out, last = s[0], codes.get(s[0], "")
    for c in s[1:]:
        code = codes.get(c, "")
        if code and code != last:
            out += code
        if c not in "HW":
            last = code
    return (out + "000")[:4]


def _translate(s, frm, to):
    s, frm, to = _str(s, "TRANSLATE"), _str(frm, "TRANSLATE"), _str(to, "TRANSLATE")
    table = {}
    for i, c in enumerate(frm):
        table.setdefault(ord(c), to[i] if i < len(to) else None)
    return s.translate(table)


def _split_part(s, delim, n):
    s, delim, n = _str(s, "SPLIT_PART"), _str(delim, "SPLIT_PART"), int(n)
    if not delim or n < 1:
        raise EvalError("SPLIT_PART: the delimiter cannot be empty and the position starts at 1")
    parts = s.split(delim)
    return parts[n - 1] if n <= len(parts) else ""


def _substr(s, start, length=None):
    s, start = _str(s, "SUBSTR"), int(start)
    i = max(len(s) + start, 0) if start < 0 else max(start, 1) - 1      # a negative start counts from the end
    if length is None:
        return s[i:]
    length = int(length)
    return "" if length < 0 else s[i:i + length]


def _concat_ws(args, row, params):
    sep = ex.evaluate(args[0], row, params)
    if sep is None:
        return None
    parts = [ex.evaluate(a, row, params) for a in args[1:]]
    return _text(sep).join(_text(p) for p in parts if p is not None)


def _hash_key(args, row, params):
    """HASH_KEY(a, b, ...): SHA-256 of the values by the same rules as the Hash Key transformation (NULL is kept distinct from empty text)."""
    return hashing.hash_hex([ex.evaluate(a, row, params) for a in args])


def _ltrim(s, chars=None):
    return _str(s, "LTRIM").lstrip(chars) if chars is not None else _str(s, "LTRIM").lstrip()


def _rtrim(s, chars=None):
    return _str(s, "RTRIM").rstrip(chars) if chars is not None else _str(s, "RTRIM").rstrip()


# ----------------------------------------------------------------------------- numbers and maths
def _trunc(x, d=0):
    x, d = _num(x, "TRUNC"), int(d)
    res = Decimal(str(x)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_DOWN)
    return int(res) if d <= 0 else res


def _power(a, b):
    a, b = _num(a, "POWER"), _num(b, "POWER")
    if isinstance(a, int) and isinstance(b, int) and b >= 0:
        if a != 0 and abs(a).bit_length() * b > 10_000:
            raise EvalError("POWER: the result is too large")
        return a ** b
    return float(a) ** float(b)


def _sqrt(x):
    x = _num(x, "SQRT")
    if isinstance(x, float):
        return math.sqrt(x)
    return Decimal(str(x)).sqrt()


def _sign(x):
    x = _num(x, "SIGN")
    return (x > 0) - (x < 0)


def _extreme(pick):
    def fn(args, row, params):
        vals = [v for v in (ex.evaluate(a, row, params) for a in args) if v is not None]
        if not vals:
            return None
        best = vals[0]
        for v in vals[1:]:
            if ex._compare("<" if pick == "least" else ">", v, best):
                best = v
        return best
    return fn


def _log(base, x):
    return math.log(_fl(x, "LOG"), _fl(base, "LOG"))


# ----------------------------------------------------------------------------- dates
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_TOKENS = ["YYYY", "MONTH", "MON", "DAY", "HH24", "HH12", "YY", "MM", "DD", "DY", "HH", "MI", "SS", "AM", "PM"]


def _tokenize_format(fmt):
    fmt = _str(fmt, "date format")
    if len(fmt) > 100:
        raise EvalError("the date format is too long")
    up, out, i = fmt.upper(), [], 0
    while i < len(fmt):
        for t in _TOKENS:
            if up.startswith(t, i):
                out.append(("tok", t))
                i += len(t)
                break
        else:
            if fmt[i].isalpha():
                raise EvalError(f"unknown date format code near {fmt[i:i + 4]!r} (use YYYY YY MM MON MONTH DD DY DAY HH24 HH12 MI SS AM)")
            out.append(("lit", fmt[i]))
            i += 1
    return out


def _format_moment(m, fmt):
    h12 = m.hour % 12 or 12
    parts = {"YYYY": f"{m.year:04d}", "YY": f"{m.year % 100:02d}", "MM": f"{m.month:02d}", "MON": _MONTHS[m.month - 1][:3], "MONTH": _MONTHS[m.month - 1],
             "DD": f"{m.day:02d}", "DY": _DAYS[m.weekday()][:3], "DAY": _DAYS[m.weekday()], "HH24": f"{m.hour:02d}", "HH12": f"{h12:02d}", "HH": f"{h12:02d}",
             "MI": f"{m.minute:02d}", "SS": f"{m.second:02d}", "AM": "AM" if m.hour < 12 else "PM", "PM": "AM" if m.hour < 12 else "PM"}
    return "".join(parts[v] if k == "tok" else v for k, v in _tokenize_format(fmt))


def _parse_moment(text, fmt, fname):
    """Text -> datetime using the format codes. The matching pattern is built only from our own codes (no user patterns)."""
    import re
    text = _str(text, fname).strip()
    if len(text) > 200:
        raise EvalError(f"{fname}: text is too long")
    pattern, order = "", []
    for kind, v in _tokenize_format(fmt):
        if kind == "lit":
            pattern += re.escape(v)
        else:
            order.append(v)
            pattern += {"YYYY": r"(\d{4})", "YY": r"(\d{2})", "MONTH": "(" + "|".join(_MONTHS) + ")", "MON": "(" + "|".join(m[:3] for m in _MONTHS) + ")",
                        "DAY": "(" + "|".join(_DAYS) + ")", "DY": "(" + "|".join(d[:3] for d in _DAYS) + ")", "AM": "(AM|PM)", "PM": "(AM|PM)"}.get(v, r"(\d{1,2})")
    m = re.fullmatch(pattern, text, re.IGNORECASE)
    if not m:
        raise EvalError(f"{fname}: {text!r} does not match the format {fmt!r}")
    got = {}
    for code, value in zip(order, m.groups()):
        got[code] = value
    try:
        if "YYYY" in got:
            year = int(got["YYYY"])
        elif "YY" in got:
            yy = int(got["YY"])
            year = 2000 + yy if yy <= 68 else 1900 + yy
        else:
            raise EvalError(f"{fname}: the format needs a year (YYYY or YY)")
        if "MM" in got:
            month = int(got["MM"])
        elif "MONTH" in got:
            month = [x.lower() for x in _MONTHS].index(got["MONTH"].lower()) + 1
        elif "MON" in got:
            month = [x[:3].lower() for x in _MONTHS].index(got["MON"].lower()) + 1
        else:
            raise EvalError(f"{fname}: the format needs a month (MM, MON or MONTH)")
        if "DD" not in got:
            raise EvalError(f"{fname}: the format needs a day (DD)")
        hour = int(got["HH24"]) if "HH24" in got else int(got.get("HH12", got.get("HH", 0)))
        ampm = (got.get("AM") or got.get("PM") or "").upper()
        if "HH24" not in got and ampm:
            hour = hour % 12 + (12 if ampm == "PM" else 0)
        return datetime(year, month, int(got["DD"]), hour, int(got.get("MI", 0)), int(got.get("SS", 0)))
    except ValueError as exc:
        raise EvalError(f"{fname}: {text!r} is not a real date or time ({exc})")


def _to_date(x, fmt=None):
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    if fmt is not None:
        return _parse_moment(x, fmt, "TO_DATE").date()
    t = _text(x).strip()
    try:
        return date.fromisoformat(t)
    except ValueError:
        try:
            return datetime.fromisoformat(t).date()
        except ValueError:
            raise EvalError(f"TO_DATE: {x!r} is not an ISO date (YYYY-MM-DD); give a format as a second argument for other layouts")


def _to_timestamp(x, fmt=None):
    if isinstance(x, datetime):
        return x
    if isinstance(x, date):
        return datetime(x.year, x.month, x.day)
    if fmt is not None:
        return _parse_moment(x, fmt, "TO_TIMESTAMP")
    try:
        return datetime.fromisoformat(_text(x).strip())
    except ValueError:
        raise EvalError(f"TO_TIMESTAMP: {x!r} is not an ISO timestamp (YYYY-MM-DD HH:MM:SS); give a format as a second argument for other layouts")


def _to_char(x, fmt=None):
    if fmt is None:
        return _text(x)
    if not isinstance(x, (date, datetime)):
        raise EvalError("TO_CHAR: a format can only be used with a date or timestamp")
    return _format_moment(_moment(x, "TO_CHAR"), fmt)


def _is_date(x, fmt=None):
    try:
        _to_date(x, fmt)
        return True
    except EvalError:
        return False


def _now(args, row, params):
    return (params or {}).get("RUN_START") or datetime.now(timezone.utc).replace(tzinfo=None)


def _current_date(args, row, params):
    return _now(args, row, params).date()


def _add_months(d, n):
    m = _moment(d, "ADD_MONTHS")
    total = m.year * 12 + (m.month - 1) + int(n)
    year, month = divmod(total, 12)
    month += 1
    if not (1 <= year <= 9999):
        raise EvalError("ADD_MONTHS: the result is outside the supported years")
    day = min(m.day, calendar.monthrange(year, month)[1])
    return _same_kind(d, m.replace(year=year, month=month, day=day))


_UNITS = ("YEAR", "QUARTER", "MONTH", "WEEK", "DAY", "HOUR", "MINUTE", "SECOND")


def _unit(u, fname):
    u = _str(u, fname).strip().upper()
    if u not in _UNITS:
        raise EvalError(f"{fname}: unit must be one of {', '.join(_UNITS)}")
    return u


def _add_to_date(d, unit, n):
    u, n, m = _unit(unit, "ADD_TO_DATE"), int(n), _moment(d, "ADD_TO_DATE")
    if u == "YEAR":
        return _add_months(d, 12 * n)
    if u == "QUARTER":
        return _add_months(d, 3 * n)
    if u == "MONTH":
        return _add_months(d, n)
    delta = {"WEEK": timedelta(weeks=n), "DAY": timedelta(days=n), "HOUR": timedelta(hours=n), "MINUTE": timedelta(minutes=n), "SECOND": timedelta(seconds=n)}[u]
    try:
        out = m + delta
    except OverflowError:
        raise EvalError("ADD_TO_DATE: the result is outside the supported years")
    return out if (isinstance(d, datetime) or u in ("HOUR", "MINUTE", "SECOND")) else out.date()


def _months_between(a, b):
    months = (a.year - b.year) * 12 + (a.month - b.month)
    ra, rb = (a.day, a.time()), (b.day, b.time())
    if months > 0 and ra < rb:
        months -= 1
    elif months < 0 and ra > rb:
        months += 1
    return months


def _date_diff(d1, d2, unit):
    u, a, b = _unit(unit, "DATE_DIFF"), _moment(d1, "DATE_DIFF"), _moment(d2, "DATE_DIFF")
    if u in ("YEAR", "QUARTER", "MONTH"):
        months = _months_between(a, b)
        return int(months / {"YEAR": 12, "QUARTER": 3, "MONTH": 1}[u])
    seconds = (a - b).total_seconds()
    return int(seconds / {"WEEK": 604800, "DAY": 86400, "HOUR": 3600, "MINUTE": 60, "SECOND": 1}[u])


def _trunc_date(d, unit):
    u, m = _unit(unit, "TRUNC_DATE"), _moment(d, "TRUNC_DATE")
    cuts = {"YEAR": m.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0),
            "QUARTER": m.replace(month=3 * ((m.month - 1) // 3) + 1, day=1, hour=0, minute=0, second=0, microsecond=0),
            "MONTH": m.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            "WEEK": (m - timedelta(days=m.weekday())).replace(hour=0, minute=0, second=0, microsecond=0),
            "DAY": m.replace(hour=0, minute=0, second=0, microsecond=0),
            "HOUR": m.replace(minute=0, second=0, microsecond=0),
            "MINUTE": m.replace(second=0, microsecond=0),
            "SECOND": m.replace(microsecond=0)}
    out = cuts[u]
    return out if isinstance(d, datetime) and u in ("HOUR", "MINUTE", "SECOND") else (out if isinstance(d, datetime) else out.date())


def _last_day(d):
    m = _moment(d, "LAST_DAY")
    return _same_kind(d, m.replace(day=calendar.monthrange(m.year, m.month)[1]))


def _make_date(y, mth, d):
    try:
        return date(int(y), int(mth), int(d))
    except ValueError as exc:
        raise EvalError(f"MAKE_DATE: not a real date ({exc})")


# ----------------------------------------------------------------------------- conversion and checks
def _to_bool(x):
    if isinstance(x, bool):
        return x
    if ex._category(x) == "number":
        return x != 0
    t = _text(x).strip().lower()
    if t in ("true", "t", "yes", "y", "1"):
        return True
    if t in ("false", "f", "no", "n", "0"):
        return False
    raise EvalError(f"TO_BOOLEAN: {x!r} is not a yes/no value")


def _to_float(x):
    try:
        return float(_text(x).strip())
    except ValueError:
        raise EvalError(f"TO_FLOAT: cannot convert {x!r}")


def _cast(x, typ):
    from .ops import TYPES, _coerce  # imported when used: ops itself imports the expression module
    t = _str(typ, "CAST").strip().lower()
    if t not in TYPES:
        raise EvalError(f"CAST: type must be one of {', '.join(TYPES)}")
    return _coerce(x, t)


def _is_number(x):
    if ex._category(x) == "number":
        return True
    try:
        return Decimal(_text(x).strip()).is_finite()
    except InvalidOperation:
        return False


def _is_integer(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, (Decimal, float)):
        return x == int(x) if math.isfinite(float(x)) else False
    try:
        int(_text(x).strip())
        return True
    except ValueError:
        return False


# ----------------------------------------------------------------------------- conditional
def _same_value(a, b):
    if a is None or b is None:
        return a is None and b is None
    return ex._category(a) == ex._category(b) and a == b


def _decode(args, row, params):
    value = ex.evaluate(args[0], row, params)
    rest = args[1:]
    for i in range(0, len(rest) - 1, 2):
        if _same_value(value, ex.evaluate(rest[i], row, params)):
            return ex.evaluate(rest[i + 1], row, params)
    return ex.evaluate(rest[-1], row, params) if len(rest) % 2 == 1 else None


def _in(args, row, params):
    value = ex.evaluate(args[0], row, params)
    if value is None:
        return None
    return any(_same_value(value, ex.evaluate(a, row, params)) for a in args[1:])


def _between(x, low, high):
    return ex._compare(">=", x, low) and ex._compare("<=", x, high)


def _nvl2(args, row, params):
    return ex.evaluate(args[1] if ex.evaluate(args[0], row, params) is not None else args[2], row, params)


def _error(args, row, params):
    msg = ex.evaluate(args[0], row, params)
    raise EvalError(_text(msg) if msg is not None else "error raised by ERROR()")


def _abort(args, row, params):
    msg = ex.evaluate(args[0], row, params)
    raise AbortRun(_text(msg) if msg is not None else "run stopped by ABORT()")


# ----------------------------------------------------------------------------- encoding
def _b64_decode(s):
    try:
        return base64.b64decode(_str(s, "BASE64_DECODE").encode("ascii"), validate=True).decode("utf-8")
    except (ValueError, UnicodeError):
        raise EvalError("BASE64_DECODE: not valid base64 text")


def _b(s, fname):
    return _str(s, fname).encode("utf-8")


# ----------------------------------------------------------------------------- the table: name -> (category, min, max, lazy, impl, signature, description, example, expected)
def _lz(fn):
    return fn


TABLE = [
    # ---- String
    ("INITCAP", "String", 1, 1, False, _initcap, "INITCAP(text)", "Capital letter at the start of every word, the rest small.", "INITCAP('hello big WORLD')", "'Hello Big World'"),
    ("LTRIM", "String", 1, 2, False, _ltrim, "LTRIM(text [, characters])", "Removes spaces (or the given characters) from the left end.", "LTRIM('xxabc', 'x')", "'abc'"),
    ("RTRIM", "String", 1, 2, False, _rtrim, "RTRIM(text [, characters])", "Removes spaces (or the given characters) from the right end.", "RTRIM('abc  ')", "'abc'"),
    ("RPAD", "String", 2, 3, False, _rpad, "RPAD(text, length [, pad])", "Pads on the right up to a length (or cuts to that length).", "RPAD('7', 3, '0')", "'700'"),
    ("INSTR", "String", 2, 4, False, _instr, "INSTR(text, search [, start [, occurrence]])", "Position of the search text (the first character is 1), or 0 when not found.", "INSTR('a-b-c', '-', 1, 2)", "4"),
    ("LEFT", "String", 2, 2, False, _left, "LEFT(text, count)", "The first characters of the text.", "LEFT('abcdef', 2)", "'ab'"),
    ("RIGHT", "String", 2, 2, False, _right, "RIGHT(text, count)", "The last characters of the text.", "RIGHT('abcdef', 2)", "'ef'"),
    ("REVERSE", "String", 1, 1, False, lambda s: _str(s, "REVERSE")[::-1], "REVERSE(text)", "The text backwards.", "REVERSE('abc')", "'cba'"),
    ("REPEAT", "String", 2, 2, False, _repeat, "REPEAT(text, times)", "The text repeated (at most 1,000,000 characters).", "REPEAT('ab', 3)", "'ababab'"),
    ("CHR", "String", 1, 1, False, _chr, "CHR(code)", "The character with that code number.", "CHR(65)", "'A'"),
    ("ASCII", "String", 1, 1, False, _ascii, "ASCII(text)", "Code number of the first character (empty text gives NULL).", "ASCII('A')", "65"),
    ("CONTAINS", "String", 2, 2, False, lambda s, t: _str(t, "CONTAINS") in _str(s, "CONTAINS"), "CONTAINS(text, part)", "True when the text contains the part.", "CONTAINS('abcdef', 'cd')", "TRUE"),
    ("STARTSWITH", "String", 2, 2, False, lambda s, t: _str(s, "STARTSWITH").startswith(_str(t, "STARTSWITH")), "STARTSWITH(text, prefix)", "True when the text starts with the prefix.", "STARTSWITH('abcdef', 'ab')", "TRUE"),
    ("ENDSWITH", "String", 2, 2, False, lambda s, t: _str(s, "ENDSWITH").endswith(_str(t, "ENDSWITH")), "ENDSWITH(text, suffix)", "True when the text ends with the suffix.", "ENDSWITH('abcdef', 'ef')", "TRUE"),
    ("CONCAT_WS", "String", 2, 50, True, _concat_ws, "CONCAT_WS(separator, a, b [, ...])", "Joins values with a separator, skipping empty values.", "CONCAT_WS('-', 'a', NULL, 'c')", "'a-c'"),
    ("LIKE", "String", 2, 2, False, _like, "LIKE(text, pattern)", "Pattern match: % stands for any characters, _ for exactly one. Case sensitive.", "LIKE('hello', 'h%o')", "TRUE"),
    ("SOUNDEX", "String", 1, 1, False, _soundex, "SOUNDEX(text)", "Sound-alike code, to match names that are spelled differently.", "SOUNDEX('Robert')", "'R163'"),
    ("TRANSLATE", "String", 3, 3, False, _translate, "TRANSLATE(text, from_chars, to_chars)", "Replaces each character of from_chars with the one at the same place in to_chars (extra ones are removed).", "TRANSLATE('a-b', '-', '_')", "'a_b'"),
    ("SPLIT_PART", "String", 3, 3, False, _split_part, "SPLIT_PART(text, delimiter, position)", "The n-th piece of a delimited text (the first piece is 1).", "SPLIT_PART('a,b,c', ',', 2)", "'b'"),
    # ---- Number
    ("CEIL", "Number", 1, 1, False, lambda x: math.ceil(_num(x, "CEIL")), "CEIL(number)", "Rounds up to a whole number.", "CEIL(2.1)", "3"),
    ("FLOOR", "Number", 1, 1, False, lambda x: math.floor(_num(x, "FLOOR")), "FLOOR(number)", "Rounds down to a whole number.", "FLOOR(2.9)", "2"),
    ("TRUNC", "Number", 1, 2, False, _trunc, "TRUNC(number [, decimals])", "Cuts off decimals without rounding (a negative count cuts the digits left of the point).", "TRUNC(2.789, 2)", "2.78"),
    ("POWER", "Number", 2, 2, False, _power, "POWER(base, exponent)", "Base raised to the exponent (exact for whole numbers).", "POWER(2, 10)", "1024"),
    ("SIGN", "Number", 1, 1, False, _sign, "SIGN(number)", "-1, 0 or 1 for negative, zero or positive.", "SIGN(-7)", "-1"),
    ("GREATEST", "Number", 1, 50, True, _extreme("greatest"), "GREATEST(a, b [, ...])", "The largest value; empty values are ignored.", "GREATEST(3, 9, 5)", "9"),
    ("LEAST", "Number", 1, 50, True, _extreme("least"), "LEAST(a, b [, ...])", "The smallest value; empty values are ignored.", "LEAST(3, 9, 5)", "3"),
    # ---- Math
    ("SQRT", "Math", 1, 1, False, _sqrt, "SQRT(number)", "Square root (not for negative numbers).", "SQRT(16)", "4"),
    ("EXP", "Math", 1, 1, False, lambda x: math.exp(_fl(x, "EXP")), "EXP(number)", "e raised to the number.", "ROUND(EXP(1), 4)", "2.7183"),
    ("LN", "Math", 1, 1, False, lambda x: math.log(_fl(x, "LN")), "LN(number)", "Natural logarithm.", "ROUND(LN(10), 4)", "2.3026"),
    ("LOG", "Math", 2, 2, False, _log, "LOG(base, number)", "Logarithm to the given base.", "LOG(2, 8)", "3.0"),
    ("LOG10", "Math", 1, 1, False, lambda x: math.log10(_fl(x, "LOG10")), "LOG10(number)", "Logarithm to base 10.", "LOG10(1000)", "3.0"),
    ("PI", "Math", 0, 0, False, lambda: math.pi, "PI()", "The number pi.", "ROUND(PI(), 4)", "3.1416"),
    ("SIN", "Math", 1, 1, False, lambda x: math.sin(_fl(x, "SIN")), "SIN(radians)", "Sine.", "SIN(0)", "0.0"),
    ("COS", "Math", 1, 1, False, lambda x: math.cos(_fl(x, "COS")), "COS(radians)", "Cosine.", "COS(0)", "1.0"),
    ("TAN", "Math", 1, 1, False, lambda x: math.tan(_fl(x, "TAN")), "TAN(radians)", "Tangent.", "TAN(0)", "0.0"),
    ("ASIN", "Math", 1, 1, False, lambda x: math.asin(_fl(x, "ASIN")), "ASIN(number)", "Inverse sine, in radians.", "ASIN(0)", "0.0"),
    ("ACOS", "Math", 1, 1, False, lambda x: math.acos(_fl(x, "ACOS")), "ACOS(number)", "Inverse cosine, in radians.", "ACOS(1)", "0.0"),
    ("ATAN", "Math", 1, 1, False, lambda x: math.atan(_fl(x, "ATAN")), "ATAN(number)", "Inverse tangent, in radians.", "ATAN(0)", "0.0"),
    ("ATAN2", "Math", 2, 2, False, lambda y, x: math.atan2(_fl(y, "ATAN2"), _fl(x, "ATAN2")), "ATAN2(y, x)", "Angle of the point (x, y), in radians.", "ATAN2(0, 1)", "0.0"),
    ("DEGREES", "Math", 1, 1, False, lambda x: math.degrees(_fl(x, "DEGREES")), "DEGREES(radians)", "Radians to degrees.", "DEGREES(0)", "0.0"),
    ("RADIANS", "Math", 1, 1, False, lambda x: math.radians(_fl(x, "RADIANS")), "RADIANS(degrees)", "Degrees to radians.", "RADIANS(0)", "0.0"),
    # ---- Date and time
    ("NOW", "Date and time", 0, 0, True, _now, "NOW()", "The time the run started, in UTC (the same value for every row of a run). Also available as $RUN_START.", "NOW()", None),
    ("CURRENT_DATE", "Date and time", 0, 0, True, _current_date, "CURRENT_DATE()", "The date the run started, in UTC. Also available as $RUN_DATE.", "CURRENT_DATE()", None),
    ("MAKE_DATE", "Date and time", 3, 3, False, _make_date, "MAKE_DATE(year, month, day)", "Builds a date from its parts.", "MAKE_DATE(2024, 3, 31)", "2024-03-31"),
    ("YEAR", "Date and time", 1, 1, False, lambda d: _moment(d, "YEAR").year, "YEAR(date)", "The year.", "YEAR(TO_DATE('2024-03-31'))", "2024"),
    ("MONTH", "Date and time", 1, 1, False, lambda d: _moment(d, "MONTH").month, "MONTH(date)", "The month number, 1 to 12.", "MONTH(TO_DATE('2024-03-31'))", "3"),
    ("DAY", "Date and time", 1, 1, False, lambda d: _moment(d, "DAY").day, "DAY(date)", "The day of the month.", "DAY(TO_DATE('2024-03-31'))", "31"),
    ("HOUR", "Date and time", 1, 1, False, lambda d: _moment(d, "HOUR").hour, "HOUR(timestamp)", "The hour, 0 to 23.", "HOUR(TO_TIMESTAMP('2024-03-31 14:05:09'))", "14"),
    ("MINUTE", "Date and time", 1, 1, False, lambda d: _moment(d, "MINUTE").minute, "MINUTE(timestamp)", "The minute, 0 to 59.", "MINUTE(TO_TIMESTAMP('2024-03-31 14:05:09'))", "5"),
    ("SECOND", "Date and time", 1, 1, False, lambda d: _moment(d, "SECOND").second, "SECOND(timestamp)", "The second, 0 to 59.", "SECOND(TO_TIMESTAMP('2024-03-31 14:05:09'))", "9"),
    ("QUARTER", "Date and time", 1, 1, False, lambda d: (_moment(d, "QUARTER").month - 1) // 3 + 1, "QUARTER(date)", "The quarter of the year, 1 to 4.", "QUARTER(TO_DATE('2024-05-01'))", "2"),
    ("DAY_OF_WEEK", "Date and time", 1, 1, False, lambda d: _moment(d, "DAY_OF_WEEK").isoweekday(), "DAY_OF_WEEK(date)", "Weekday number: Monday is 1, Sunday is 7.", "DAY_OF_WEEK(TO_DATE('2024-03-31'))", "7"),
    ("DAY_OF_YEAR", "Date and time", 1, 1, False, lambda d: _moment(d, "DAY_OF_YEAR").timetuple().tm_yday, "DAY_OF_YEAR(date)", "Day number within the year, 1 to 366.", "DAY_OF_YEAR(TO_DATE('2024-03-31'))", "91"),
    ("WEEK_OF_YEAR", "Date and time", 1, 1, False, lambda d: _moment(d, "WEEK_OF_YEAR").isocalendar()[1], "WEEK_OF_YEAR(date)", "ISO week number (weeks start on Monday).", "WEEK_OF_YEAR(TO_DATE('2024-03-31'))", "13"),
    ("LAST_DAY", "Date and time", 1, 1, False, _last_day, "LAST_DAY(date)", "The last day of that date's month.", "LAST_DAY(TO_DATE('2024-02-10'))", "2024-02-29"),
    ("ADD_MONTHS", "Date and time", 2, 2, False, _add_months, "ADD_MONTHS(date, months)", "Adds months; a day that does not exist moves back to the month's last day.", "ADD_MONTHS(TO_DATE('2024-01-31'), 1)", "2024-02-29"),
    ("ADD_TO_DATE", "Date and time", 3, 3, False, _add_to_date, "ADD_TO_DATE(date, unit, amount)", "Adds an amount of YEAR, QUARTER, MONTH, WEEK, DAY, HOUR, MINUTE or SECOND.", "ADD_TO_DATE(TO_DATE('2024-03-31'), 'WEEK', 1)", "2024-04-07"),
    ("DATE_DIFF", "Date and time", 3, 3, False, _date_diff, "DATE_DIFF(date1, date2, unit)", "Whole units from date2 to date1 (negative when date1 is earlier).", "DATE_DIFF(TO_DATE('2024-03-31'), TO_DATE('2024-03-01'), 'DAY')", "30"),
    ("TRUNC_DATE", "Date and time", 2, 2, False, _trunc_date, "TRUNC_DATE(date, unit)", "Cuts a date back to the start of its YEAR, QUARTER, MONTH, WEEK, DAY, HOUR or MINUTE.", "TRUNC_DATE(TO_DATE('2024-03-31'), 'MONTH')", "2024-03-01"),
    ("TO_TIMESTAMP", "Date and time", 1, 2, False, _to_timestamp, "TO_TIMESTAMP(text [, format])", "Converts text to a timestamp: ISO layout by default, or with format codes YYYY YY MM MON MONTH DD DY DAY HH24 HH12 MI SS AM.", "TO_TIMESTAMP('31/03/2024 14:05', 'DD/MM/YYYY HH24:MI')", "2024-03-31 14:05:00"),
    # ---- Conversion
    ("TO_FLOAT", "Conversion", 1, 1, False, _to_float, "TO_FLOAT(value)", "Converts text or a number to a floating-point number.", "TO_FLOAT('1.5')", "1.5"),
    ("TO_BOOLEAN", "Conversion", 1, 1, False, _to_bool, "TO_BOOLEAN(value)", "Converts yes/no, true/false, y/n, t/f, 1/0 (or a number) to a boolean.", "TO_BOOLEAN('yes')", "TRUE"),
    ("CAST", "Conversion", 2, 2, False, _cast, "CAST(value, 'type')", "Converts to a type: string, integer, decimal, float, boolean, date or timestamp.", "CAST('42', 'integer')", "42"),
    # ---- Checks
    ("IS_NUMBER", "Checks", 1, 1, False, _is_number, "IS_NUMBER(value)", "True when the value is a number or text that reads as one.", "IS_NUMBER('12.5')", "TRUE"),
    ("IS_INTEGER", "Checks", 1, 1, False, _is_integer, "IS_INTEGER(value)", "True when the value is a whole number or text that reads as one.", "IS_INTEGER('12.5')", "FALSE"),
    ("IS_DATE", "Checks", 1, 2, False, _is_date, "IS_DATE(text [, format])", "True when the text is a valid date (ISO layout, or the given format).", "IS_DATE('2024-02-30')", "FALSE"),
    ("IS_SPACES", "Checks", 1, 1, False, lambda s: _str(s, "IS_SPACES").strip() == "", "IS_SPACES(text)", "True when the text is empty or only spaces.", "IS_SPACES('   ')", "TRUE"),
    # ---- Conditional
    ("DECODE", "Conditional", 3, 50, True, _decode, "DECODE(value, search1, result1 [, search2, result2 ...] [, default])", "Compares a value with each search value in turn and returns the matching result (an empty value matches an empty value).", "DECODE('B', 'A', 1, 'B', 2, 0)", "2"),
    ("IN", "Conditional", 2, 50, True, _in, "IN(value, a, b [, ...])", "True when the value equals any of the listed values.", "IN('b', 'a', 'b', 'c')", "TRUE"),
    ("BETWEEN", "Conditional", 3, 3, False, _between, "BETWEEN(value, low, high)", "True when the value is from low to high, both included.", "BETWEEN(5, 1, 10)", "TRUE"),
    # ---- Empty values
    ("NVL", "Empty values", 2, 2, True, lambda args, row, params: ex._coalesce(args, row, params), "NVL(value, replacement)", "The replacement when the value is empty (same as COALESCE with two values).", "NVL(NULL, 'n/a')", "'n/a'"),
    ("NVL2", "Empty values", 3, 3, True, _nvl2, "NVL2(value, if_not_empty, if_empty)", "Chooses between two results depending on whether the value is empty.", "NVL2('x', 'full', 'empty')", "'full'"),
    # ---- Encoding
    ("MD5", "Encoding", 1, 1, False, lambda s: hashlib.md5(_b(s, "MD5")).hexdigest(), "MD5(text)", "MD5 fingerprint as 32 hex characters (for matching and keys, not for security).", "MD5('abc')", "'900150983cd24fb0d6963f7d28e17f72'"),
    ("SHA256", "Encoding", 1, 1, False, lambda s: hashlib.sha256(_b(s, "SHA256")).hexdigest(), "SHA256(text)", "SHA-256 fingerprint as 64 hex characters.", "SUBSTR(SHA256('abc'), 1, 16)", "'ba7816bf8f01cfea'"),
    ("HASH_KEY", "Encoding", 1, 50, True, _hash_key, "HASH_KEY(a [, b ...])", "SHA-256 key of one or more values (64 hex characters). Empty values are allowed and differ from empty text. Gives exactly the same key as the Hash Key transformation with default settings and these fields in this order.", "SUBSTR(HASH_KEY('a', 'b'), 1, 16)", "'c830d3fccacced47'"),
    ("CRC32", "Encoding", 1, 1, False, lambda s: zlib.crc32(_b(s, "CRC32")), "CRC32(text)", "A short checksum number.", "CRC32('abc')", "891568578"),
    ("BASE64_ENCODE", "Encoding", 1, 1, False, lambda s: base64.b64encode(_b(s, "BASE64_ENCODE")).decode("ascii"), "BASE64_ENCODE(text)", "Text to base64.", "BASE64_ENCODE('hello')", "'aGVsbG8='"),
    ("BASE64_DECODE", "Encoding", 1, 1, False, _b64_decode, "BASE64_DECODE(text)", "Base64 back to text.", "BASE64_DECODE('aGVsbG8=')", "'hello'"),
    # ---- Errors
    ("ERROR", "Errors", 1, 1, True, _error, "ERROR(message)", "Rejects the current row with your message. Use it in a branch: IIF(AMOUNT < 0, ERROR('negative amount'), AMOUNT).", "IIF(1 = 2, ERROR('never'), 'fine')", "'fine'"),
    ("ABORT", "Errors", 1, 1, True, _abort, "ABORT(message)", "Stops the whole run (and rolls the targets back) with your message.", "IIF(1 = 2, ABORT('never'), 'fine')", "'fine'"),
]


def register(functions, docs):
    for name, category, lo, hi, lazy, impl, signature, description, example, expected in TABLE:
        if name in functions and name not in _REPLACES:
            raise RuntimeError(f"function {name} is defined twice")
        functions[name] = (lo, hi, lazy, impl)
        docs[name] = (category, signature, description, example, expected)
    # existing functions whose behaviour or documentation grew
    functions["SUBSTR"] = (2, 3, False, _substr)
    functions["TO_DATE"] = (1, 2, False, _to_date)
    functions["TO_CHAR"] = (1, 2, False, _to_char)
    functions["ADD_DAYS"] = (2, 2, False, lambda d, n: _add_to_date(_to_date(d) if isinstance(d, str) else d, "DAY", n))  # text dates still work, as before


# names this module replaces in the base table; none of the TABLE entries do
_REPLACES = set()
