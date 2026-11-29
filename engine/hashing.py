"""Canonical hashing shared by the Hash Key transformation and the HASH_KEY() expression function.

One rule set, so the same values always give the same hash wherever they are hashed:

  * every value is first turned into canonical text (see canonical_text);
  * NULL is written as the marker ``N`` (so NULL and the empty text are different), or, with
    null_handling="empty", exactly like the empty text;
  * every non-NULL value is written as ``<length>:<text>``, which makes the combination unambiguous
    ("ab","c" never equals "a","bc");
  * the parts are joined with ``|``, an optional salt is put in front, and the result is hashed with the
    chosen algorithm (SHA-256 by default) as UTF-8.

Data types: values are compared by their canonical TEXT, not by their Python type, so the integer 1, the
decimal 1.00, the float 1.0 and the text "1" all give the same hash. Numbers are normalised (no trailing
zeros, no exponent, -0 is 0). Text that merely looks like a number is NOT reformatted ("1.50" differs from
1.5): convert it upstream (TO_DECIMAL) when sources disagree. Dates are ISO (2024-03-31), timestamps are ISO
with a T (2024-03-31T14:05:09; time zones are converted to UTC), booleans are true / false, bytes are hex.
"""
import hashlib
import unicodedata
from datetime import date, datetime, timezone
from decimal import Decimal

ALGORITHMS = ("sha256", "sha384", "sha512")
NULL_MODES = ("marker", "empty")
_NULL = "N"
_SEP = "|"
INT_BITS = 63   # an integer hash keeps the first 63 bits, so it always fits a signed 64-bit column and is never negative


def _decimal_text(d):
    if d.is_nan():
        return "NaN"
    if d.is_infinite():
        return "Infinity" if d > 0 else "-Infinity"
    text = format(d, "f")                     # exact: never rounds, never uses an exponent
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def canonical_text(value, trim=False, case_sensitive=True):
    """The canonical text of one value, or None for NULL."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        return _decimal_text(value)
    if isinstance(value, float):
        if value != value:
            return "NaN"
        if value in (float("inf"), float("-inf")):
            return "Infinity" if value > 0 else "-Infinity"
        return _decimal_text(Decimal(repr(value)))       # repr is the shortest exact-roundtrip text: 0.1 stays 0.1
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    text = unicodedata.normalize("NFC", str(value))
    if trim:
        text = text.strip()
    if not case_sensitive:
        text = text.lower()
    return text


def payload(values, null_handling="marker", trim=False, case_sensitive=True):
    """The text that is hashed for a list of values (in the order given)."""
    parts = []
    for v in values:
        t = canonical_text(v, trim, case_sensitive)
        if t is None:
            if null_handling == "empty":
                t = ""
            else:
                parts.append(_NULL)
                continue
        parts.append(f"{len(t)}:{t}")
    return _SEP.join(parts)


def digest(values, algorithm="sha256", salt="", null_handling="marker", trim=False, case_sensitive=True):
    """The raw digest (bytes) of a list of values."""
    data = (salt or "") + payload(values, null_handling, trim, case_sensitive)
    return hashlib.new(algorithm, data.encode("utf-8")).digest()


def hash_hex(values, **options):
    return digest(values, **options).hex()


def hash_int(values, **options):
    """The first 63 bits of the digest as a non-negative whole number."""
    return int.from_bytes(digest(values, **options)[:8], "big") >> (64 - INT_BITS)
