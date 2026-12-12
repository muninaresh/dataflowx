"""M35: the masking algorithms (pure functions, no operator, no mapping, no I/O). engine/ops_masking.py wires them into a node.

IMPORTANT, in plain words (the designer and NOTES.md repeat it):
  * Everything here is IRREVERSIBLE MASKING. It is not encryption and not reversible tokenization: there is no key that gives the original back.
  * Character replacement, partial masking and random masking are *obfuscation*. They are not a cryptographic protection, and values that keep
    part of the original (a prefix, a suffix, the format) still reveal that part. Do not describe them as encryption.
  * Non-deterministic mode draws from the operating system's CSPRNG (``secrets``): different on every run, never repeatable.
  * Deterministic mode is keyed pseudonymization: HMAC-SHA-256(key, column | canonical value) drives every random choice, so the same input
    and the same key always give the same masked value (joins on masked keys keep working). Whoever holds the key can re-run the mapping and
    compare values, so the key must stay secret (a reference such as env:DFX_SECRET_MASKING_KEY, never the key itself in a mapping).
    Different values can collide: it is not a one-to-one mapping.

Nothing in this module logs or formats an input value into a message. Errors raised here (MaskError) name the technique and the reason only.
"""
import hashlib
import hmac
import re
import secrets
import string
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from . import hashing

TECHNIQUES = ("full", "partial", "char_replace", "random", "null", "constant", "format_preserving", "conditional")
BASE_TECHNIQUES = tuple(t for t in TECHNIQUES if t != "conditional")     # what a conditional branch can apply
TEXT_TECHNIQUES = ("full", "partial", "char_replace")                    # they write mask characters, so their natural result is text
FORMATS = ("auto", "phone", "email", "date", "numeric", "alphanumeric")
CHARSETS = {"digits": string.digits, "letters": string.ascii_letters, "uppercase": string.ascii_uppercase,
            "lowercase": string.ascii_lowercase, "alphanumeric": string.ascii_letters + string.digits}
TARGETS = ("letters", "digits", "alphanumeric", "listed", "except_listed")
LENGTH_MODES = ("same", "fixed", "range")
VALUE_TYPES = ("string", "integer", "decimal", "float", "boolean", "date", "timestamp")
ON_ERROR = ("reject", "null")
MAX_LENGTH = 1000
DEFAULT_CHAR = "X"
DEFAULT_RANDOM_LENGTH = 8        # NULL / empty has no length of its own
DEFAULT_MIN_DATE, DEFAULT_MAX_DATE = "1950-01-01", "2005-12-31"
DEFAULT_SHIFT_DAYS = 365
DEFAULT_EMAIL_DOMAIN = "example.com"
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y", "%Y%m%d")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_KEY_REF = re.compile(r"^env:DFX_SECRET_[A-Z0-9_]{1,64}$")
MIN_KEY_CHARS = 16


class MaskError(Exception):
    """A value cannot be masked with the configured rule. The message never contains the value."""


class ConditionError(MaskError):
    """The condition of a rule could not be evaluated for a row."""


# ------------------------------------------------------------------------------------------------ randomness
class _System:
    """Non-deterministic: the operating system's CSPRNG."""
    deterministic = False

    def randbelow(self, n):
        return secrets.randbelow(n)


class _Keyed:
    """Deterministic: an HMAC-SHA-256 stream seeded by (key, label, canonical value). Same inputs, same stream."""
    deterministic = True

    def __init__(self, key, label, text):
        self._seed = hmac.new(key, f"{label}\x00{text}".encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
        self._counter, self._buf = 0, b""

    def _bytes(self, n):
        while len(self._buf) < n:
            self._buf += hmac.new(self._seed, self._counter.to_bytes(8, "big"), hashlib.sha256).digest()
            self._counter += 1
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def randbelow(self, n):
        if n <= 0:
            raise MaskError("empty range of choices")
        if n == 1:
            return 0
        width = (n.bit_length() + 7) // 8 + 8          # 64 spare bits: the modulo bias is below 2**-64
        return int.from_bytes(self._bytes(width), "big") % n


class Randomness:
    """Hands out one random source per value. key=None: non-deterministic; key=bytes: deterministic and keyed."""

    def __init__(self, key=None):
        if key is not None and len(key) < MIN_KEY_CHARS:
            raise ValueError("the masking key is too short")
        self.key = key
        self.deterministic = key is not None

    def for_value(self, label, value):
        if self.key is None:
            return _System()
        text = hashing.canonical_text(value)
        return _Keyed(self.key, label, "N" if text is None else "v:" + text)


def _pick(rng, chars):
    return chars[rng.randbelow(len(chars))]


def _between(rng, lo, hi):
    return lo + rng.randbelow(hi - lo + 1)


# ------------------------------------------------------------------------------------------------ value helpers
def value_type(v):
    """The datatype of a runtime value (used when the designer could not know the column's type)."""
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, Decimal):
        return "decimal"
    if isinstance(v, float):
        return "float"
    if isinstance(v, datetime):
        return "timestamp"
    if isinstance(v, date):
        return "date"
    return "string"


def plain_text(v):
    """A value as the text a person would read (numbers without an exponent, dates in ISO form). Never used in a message."""
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f") if v == v and v not in (float("inf"), float("-inf")) else repr(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


def parse_typed(text, typ):
    """Text -> a value of datatype `typ`, or MaskError (no value in the message)."""
    try:
        if typ == "string":
            return text
        t = text.strip()
        if typ == "integer":
            return int(t)
        if typ == "decimal":
            return Decimal(t)
        if typ == "float":
            return float(t)
        if typ == "boolean":
            low = t.lower()
            if low in ("true", "1", "yes", "y"):
                return True
            if low in ("false", "0", "no", "n"):
                return False
            raise ValueError
        if typ == "date":
            return date.fromisoformat(t)
        if typ == "timestamp":
            return datetime.fromisoformat(t)
    except (ValueError, ArithmeticError):
        raise MaskError(f"the masked text is not a valid {typ} (choose output type string, or a mask that fits the type)") from None
    raise MaskError(f"unknown datatype {typ}")


def coerce(value, typ):
    """The result of a technique as datatype `typ` (None stays None)."""
    if value is None or typ is None or typ == value_type(value):
        return value
    if typ == "string":
        return plain_text(value)
    if typ == "decimal" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return Decimal(repr(value))
    if typ == "float" and isinstance(value, (int, Decimal)) and not isinstance(value, bool):
        return float(value)
    if typ == "timestamp" and type(value) is date:
        return datetime(value.year, value.month, value.day)
    if typ == "date" and isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return parse_typed(value, typ)
    raise MaskError(f"the masked value cannot be stored as {typ}")


# ------------------------------------------------------------------------------------------------ the techniques
def _length(p, original_len, rng):
    mode = p.get("length_mode", "same")
    if mode == "fixed":
        return p["fixed_length"]
    if mode == "range":
        return _between(rng, p["min_length"], p["max_length"])
    return original_len if original_len else min(p.get("fixed_length") or DEFAULT_RANDOM_LENGTH, MAX_LENGTH)


def full(value, p, rng):
    text = plain_text(value)
    n = p["fixed_length"] if p.get("length_mode") == "fixed" else len(text)
    return p.get("char", DEFAULT_CHAR) * n


def partial(value, p, rng):
    text = plain_text(value)
    pre, suf = p.get("keep_prefix", 0), p.get("keep_suffix", 0)
    if len(text) <= pre + suf:                      # nothing would be hidden: hide all of it rather than show it
        return p.get("char", DEFAULT_CHAR) * len(text)
    return text[:pre] + p.get("char", DEFAULT_CHAR) * (len(text) - pre - suf) + (text[len(text) - suf:] if suf else "")


def char_replace(value, p, rng):
    text, c = plain_text(value), p.get("char", DEFAULT_CHAR)
    target, listed = p.get("target", "letters"), p.get("chars", "")
    cs = p.get("case_sensitive", True)
    if not cs:
        listed = listed.lower() + listed.upper()

    def hit(ch):
        if target == "letters":
            return ch.isalpha()
        if target == "digits":
            return ch.isdigit()
        if target == "alphanumeric":
            return ch.isalnum()
        if target == "listed":
            return ch in listed
        return ch not in listed                      # except_listed
    return "".join(c if hit(ch) else ch for ch in text)


def _random_text(p, rng, original_len):
    n = _length(p, original_len, rng)
    chars = p.get("custom_chars") if p.get("charset") == "custom" else CHARSETS[p.get("charset", "alphanumeric")]
    return "".join(_pick(rng, chars) for _ in range(n))


def _digit_count(n):
    return len(str(abs(n)))


def _random_integer(value, p, rng):
    if p.get("min") is not None or p.get("max") is not None:
        lo = int(p["min"]) if p.get("min") is not None else 0
        hi = int(p["max"]) if p.get("max") is not None else max(lo, 2 ** 31 - 1)
        return _between(rng, lo, hi)
    d = _digit_count(value) if isinstance(value, int) else 9
    lo, hi = (10 ** (d - 1) if d > 1 else 0), 10 ** d - 1          # same number of digits as the original, no leading zero
    n = _between(rng, lo, hi)
    return -n if isinstance(value, int) and value < 0 else n


def _random_decimal(value, p, rng, as_float):
    if isinstance(value, Decimal) and value.is_finite():
        scale = max(-value.as_tuple().exponent, 0)
    elif isinstance(value, float):
        scale = 2
    else:
        scale = 2
    scale = p["scale"] if p.get("scale") is not None else scale
    q = Decimal(1).scaleb(-scale)
    if p.get("min") is not None or p.get("max") is not None:
        lo = Decimal(str(p["min"])) if p.get("min") is not None else Decimal(0)
        hi = Decimal(str(p["max"])) if p.get("max") is not None else max(lo, Decimal(1000000))
    else:
        base = abs(int(value)) if isinstance(value, (int, Decimal, float)) and not isinstance(value, bool) and value == value else 0
        d = len(str(base))
        lo, hi = Decimal(10 ** (d - 1) if d > 1 else 0), Decimal(10 ** d) - q
    lo_u, hi_u = int((lo / q).to_integral_value(ROUND_CEILING)), int((hi / q).to_integral_value(ROUND_FLOOR))
    if hi_u < lo_u:
        raise MaskError("random range is empty at this number of decimals")
    out = Decimal(_between(rng, lo_u, hi_u)).scaleb(-scale)
    return float(out) if as_float else out


def _bound(text, default):
    return datetime.fromisoformat(text or default)


def _random_date(p, rng, with_time):
    lo, hi = _bound(p.get("min_date"), DEFAULT_MIN_DATE), _bound(p.get("max_date"), DEFAULT_MAX_DATE)
    if with_time:
        seconds = int((hi - lo).total_seconds())
        return lo + timedelta(seconds=rng.randbelow(seconds + 1))
    return (lo + timedelta(days=rng.randbelow((hi.date() - lo.date()).days + 1))).date()


def random_value(value, p, rng, typ=None):
    t = typ or value_type(value)
    if t == "integer":
        return _random_integer(value, p, rng)
    if t in ("decimal", "float"):
        return _random_decimal(value, p, rng, t == "float")
    if t in ("date", "timestamp"):
        return _random_date(p, rng, t == "timestamp")
    if t == "boolean":
        return bool(rng.randbelow(2))
    original = plain_text(value) if value is not None else ""
    return _random_text(p, rng, len(original))


def constant(value, p, rng, typ=None):
    return parse_typed(p["value"], typ or "string")


# ---- format preserving
def _mask_chars(text, rng, mode, keep_prefix, keep_suffix, first_nonzero):
    """Replace digits by random digits (and, in 'alphanumeric' mode, letters by random letters of the same case). Everything else stays."""
    pos = [i for i, ch in enumerate(text) if ch.isalnum()]
    kept = set(pos[:keep_prefix]) | set(pos[len(pos) - keep_suffix:] if keep_suffix else [])
    out, first_digit_done = list(text), False
    for i in pos:
        if i in kept:
            first_digit_done = first_digit_done or text[i].isdigit()
            continue
        ch = text[i]
        if ch.isdigit():
            digit_lo = 1 if (first_nonzero and not first_digit_done and ch != "0" and i == pos[0]) else 0
            out[i] = str(_between(rng, digit_lo, 9))
            first_digit_done = True
        elif mode == "alphanumeric" and ch.isascii() and ch.isalpha():
            out[i] = _pick(rng, string.ascii_uppercase if ch.isupper() else string.ascii_lowercase)
    return "".join(out)


def _email(text, p, rng):
    if not _EMAIL.match(text):
        raise MaskError("the value is not a valid email address")
    domain = text.rsplit("@", 1)[1] if p.get("keep_domain") else (p.get("email_domain") or DEFAULT_EMAIL_DOMAIN)
    return "user" + "".join(_pick(rng, string.digits) for _ in range(6)) + "@" + domain


def _shift_days(p, rng):
    n = p.get("max_shift_days", DEFAULT_SHIFT_DAYS)
    days = _between(rng, 1, n)
    return days if rng.randbelow(2) else -days


def _date(value, p, rng):
    delta = timedelta(days=_shift_days(p, rng))
    try:
        if isinstance(value, (date, datetime)):
            return value + delta
        fmt = p.get("date_format") or "%Y-%m-%d"
        return (datetime.strptime(value.strip(), fmt) + delta).strftime(fmt)
    except (ValueError, OverflowError):
        raise MaskError("the value is not a date in the configured format") from None


def format_preserving(value, p, rng, typ=None):
    fmt = p.get("format", "auto")
    t = typ or value_type(value)
    if fmt == "auto":
        fmt = "date" if t in ("date", "timestamp") else "numeric" if t in ("integer", "decimal", "float") else "alphanumeric"
    if fmt == "date":
        return _date(value, p, rng)
    text = plain_text(value)
    if fmt == "email":
        return _email(text, p, rng)
    pre, suf = p.get("keep_prefix", 0), p.get("keep_suffix", 0)
    if fmt in ("phone", "numeric"):
        out = _mask_chars(text, rng, "numeric", pre, suf, True)
        return parse_typed(out, value_type(value)) if not isinstance(value, str) and value_type(value) in ("integer", "decimal", "float") else out
    return _mask_chars(text, rng, "alphanumeric", pre, suf, False)       # alphanumeric


# ------------------------------------------------------------------------------------------------ parameter checks (build time)
def _whole(v, lo=0, hi=None):
    return isinstance(v, int) and not isinstance(v, bool) and v >= lo and (hi is None or v <= hi)


def _number(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return v == v
    try:
        Decimal(str(v).strip())
        return isinstance(v, str) and v.strip() != ""
    except Exception:
        return False


def _iso(v):
    try:
        datetime.fromisoformat(str(v))
        return isinstance(v, str)
    except ValueError:
        return False


def check_key_ref(ref):
    """Message about a key reference, or None. Only env:DFX_SECRET_NAME references are accepted: never the key itself."""
    if not isinstance(ref, str) or not _KEY_REF.match(ref):
        return "key reference must look like env:DFX_SECRET_NAME (the secret itself is never stored in a mapping)"
    return None


def check_params(technique, p, out_type=None):
    """Problems with the settings of one technique (a dict). Only the settings that belong to the technique are looked at: a setting that does
    not apply is reported, never silently ignored. Returns a list of messages (empty = fine)."""
    msgs = []
    if technique not in BASE_TECHNIQUES:
        return [f"technique {technique!r} is not one of {', '.join(BASE_TECHNIQUES)}"]
    allowed = {"technique", "char", "keep_prefix", "keep_suffix", "length_mode", "fixed_length", "target", "chars", "case_sensitive", "charset", "custom_chars",
               "min_length", "max_length", "min", "max", "scale", "min_date", "max_date", "value", "format", "email_domain", "keep_domain", "date_format",
               "max_shift_days", "condition"}
    relevant = {
        "full": {"char", "length_mode", "fixed_length"},
        "partial": {"char", "keep_prefix", "keep_suffix"},
        "char_replace": {"char", "target", "chars", "case_sensitive"},
        "random": {"charset", "custom_chars", "length_mode", "fixed_length", "min_length", "max_length", "min", "max", "scale", "min_date", "max_date"},
        "null": set(),
        "constant": {"value"},
        "format_preserving": {"format", "keep_prefix", "keep_suffix", "email_domain", "keep_domain", "date_format", "max_shift_days"},
    }[technique]
    stray = sorted(k for k in p if k in allowed and k not in relevant and k not in ("technique", "condition") and p[k] not in (None, "", False))
    if stray:
        msgs.append(f"{', '.join(stray)} {'does' if len(stray) == 1 else 'do'} not apply to {technique.replace('_', ' ')} masking: remove {'it' if len(stray) == 1 else 'them'}")
    c = p.get("char", DEFAULT_CHAR)
    if "char" in relevant and (not isinstance(c, str) or len(c) != 1 or c.isspace() and c != " " or ord(c) < 32):
        msgs.append("masking character must be exactly one printable character, for example X, * or #")
    if technique == "full":
        mode = p.get("length_mode", "same")
        if mode not in ("same", "fixed"):
            msgs.append("length_mode must be 'same' (as long as the original) or 'fixed'")
        if mode == "fixed" and not _whole(p.get("fixed_length"), 1, MAX_LENGTH):
            msgs.append(f"fixed length must be a whole number from 1 to {MAX_LENGTH}")
    elif technique == "partial":
        for k in ("keep_prefix", "keep_suffix"):
            if k in p and not _whole(p[k], 0, MAX_LENGTH):
                msgs.append(f"{k.replace('_', ' ')} must be a whole number from 0 to {MAX_LENGTH}")
        if not p.get("keep_prefix") and not p.get("keep_suffix"):
            msgs.append("partial masking needs at least one character to retain at the beginning or at the end (use full masking to hide everything)")
    elif technique == "char_replace":
        if p.get("target", "letters") not in TARGETS:
            msgs.append(f"target must be one of {', '.join(TARGETS)}")
        if p.get("target") in ("listed", "except_listed") and not (isinstance(p.get("chars"), str) and p["chars"]):
            msgs.append("list the characters to replace (or to keep)")
        if "case_sensitive" in p and not isinstance(p["case_sensitive"], bool):
            msgs.append("case_sensitive must be true or false")
    elif technique == "random":
        if p.get("charset", "alphanumeric") not in (*CHARSETS, "custom"):
            msgs.append(f"character set must be one of {', '.join([*CHARSETS, 'custom'])}")
        if p.get("charset") == "custom":
            cc = p.get("custom_chars")
            if not (isinstance(cc, str) and 1 <= len(cc) <= 256):
                msgs.append("a custom character set needs 1 to 256 characters")
        mode = p.get("length_mode", "same")
        if mode not in LENGTH_MODES:
            msgs.append(f"length_mode must be one of {', '.join(LENGTH_MODES)}")
        if mode == "fixed" and not _whole(p.get("fixed_length"), 1, MAX_LENGTH):
            msgs.append(f"fixed length must be a whole number from 1 to {MAX_LENGTH}")
        if mode == "range":
            lo, hi = p.get("min_length"), p.get("max_length")
            if not (_whole(lo, 1, MAX_LENGTH) and _whole(hi, 1, MAX_LENGTH)):
                msgs.append(f"minimum and maximum length must be whole numbers from 1 to {MAX_LENGTH}")
            elif lo > hi:
                msgs.append("minimum length is greater than maximum length")
        for k in ("min", "max"):
            if p.get(k) not in (None, "") and not _number(p[k]):
                msgs.append(f"{k} must be a number")
        if all(p.get(k) not in (None, "") and _number(p[k]) for k in ("min", "max")) and Decimal(str(p["min"])) > Decimal(str(p["max"])):
            msgs.append("min is greater than max")
        if p.get("scale") not in (None, "") and not _whole(p["scale"], 0, 12):
            msgs.append("decimals must be a whole number from 0 to 12")
        for k in ("min_date", "max_date"):
            if p.get(k) not in (None, "") and not _iso(p[k]):
                msgs.append(f"{k} must be an ISO date such as 1950-01-31")
        if all(p.get(k) not in (None, "") and _iso(p[k]) for k in ("min_date", "max_date")) and datetime.fromisoformat(p["min_date"]) > datetime.fromisoformat(p["max_date"]):
            msgs.append("min_date is after max_date")
    elif technique == "constant":
        v = p.get("value")
        if not isinstance(v, str) or v == "":
            msgs.append("a replacement value is required for constant replacement")
        elif out_type:
            try:
                parse_typed(v, out_type)
            except MaskError:
                msgs.append(f"the replacement value is not a valid {out_type} (the column's output datatype)")
    elif technique == "format_preserving":
        if p.get("format", "auto") not in FORMATS:
            msgs.append(f"format must be one of {', '.join(FORMATS)}")
        for k in ("keep_prefix", "keep_suffix"):
            if k in p and not _whole(p[k], 0, MAX_LENGTH):
                msgs.append(f"{k.replace('_', ' ')} must be a whole number from 0 to {MAX_LENGTH}")
        if "max_shift_days" in p and not _whole(p["max_shift_days"], 1, 36500):
            msgs.append("maximum shift must be a whole number of days from 1 to 36500")
        if p.get("email_domain") and not re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", str(p["email_domain"])):
            msgs.append("email domain must look like example.com")
        if p.get("date_format"):
            try:
                datetime(2001, 2, 3).strftime(p["date_format"])
                if not any(x in p["date_format"] for x in ("%Y", "%y")) or "%" not in p["date_format"]:
                    raise ValueError
            except (ValueError, TypeError):
                msgs.append("date format must be a Python date format with a year, for example %Y-%m-%d")
    return msgs


def apply(technique, value, p, rng, typ=None):
    """One technique applied to one NON-NULL value (or, for 'constant', 'random', 'null', to nothing). Returns the new value."""
    if technique == "null":
        return None
    if technique == "full":
        return full(value, p, rng)
    if technique == "partial":
        return partial(value, p, rng)
    if technique == "char_replace":
        return char_replace(value, p, rng)
    if technique == "random":
        return random_value(value, p, rng, typ)
    if technique == "constant":
        return constant(value, p, rng, typ)
    if technique == "format_preserving":
        return format_preserving(value, p, rng, typ)
    raise MaskError(f"unknown technique {technique}")


def apply_changed(technique, value, p, rng, typ=None):
    """Like apply, but random and format-preserving results are drawn again (up to 8 times) when they equal the original."""
    out = apply(technique, value, p, rng, typ)
    if technique in ("random", "format_preserving") and value is not None:
        for _ in range(8):
            if out != value:
                break
            out = apply(technique, value, p, rng, typ)
    return out
