"""JSON parser utility: JSON text -> the framework's internal representation.

Built on the standard library `json` module; there is no custom parsing. The internal representation is plain Python:
    object -> dict (key order of the text is kept)      array -> list      string -> str      true / false -> bool
    null -> None      integer -> int (any size)         number with a fraction or exponent -> Decimal (no precision lost)
Every other component of the framework works on exactly this representation, whether it came from `parse` or from a
database driver that already returned dicts and lists.

Valid or malformed is decided here and nowhere else: `parse` raises JsonParseError, `is_valid` answers yes or no.
Rejected as malformed: NaN / Infinity, unpaired surrogates (\\ud800 alone), nesting deeper than the interpreter can hold,
more than `max_bytes`, and, only when asked (`duplicate_keys="error"`), an object that repeats a key.
"""
import json
import re
from decimal import Decimal

from .errors import JsonLimitError, JsonParseError

DEFAULT_MAX_BYTES = 256 * 1024 * 1024
DUPLICATE_KEYS = ("last", "error")        # "last": the last value wins (the standard library's behaviour)
_SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")


def _refuse_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def _strict_pairs(pairs):
    seen = set()
    for key, _ in pairs:
        if key in seen:
            raise ValueError("an object repeats a key")
        seen.add(key)
    return dict(pairs)


def _check_surrogates(value, depth=0):
    """json accepts \\ud800 (a lone surrogate); the text could then not be written as UTF-8. Only walked when the text has such an escape."""
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            try:
                v.encode("utf-8")
            except UnicodeEncodeError:
                raise JsonParseError("a string contains an unpaired surrogate escape, which is not valid Unicode") from None
        elif isinstance(v, dict):
            for k, x in v.items():
                stack.append(k)
                stack.append(x)
        elif isinstance(v, list):
            stack.extend(v)


def parse(value, *, max_bytes=DEFAULT_MAX_BYTES, duplicate_keys="last"):
    """JSON text (str, or UTF-8 bytes) -> Python. Already parsed values (dict, list) pass through unchanged.
    None and blank text give None (no document). Raises JsonParseError (malformed) or JsonLimitError (too large)."""
    if value is None or isinstance(value, (dict, list)):
        return value
    if duplicate_keys not in DUPLICATE_KEYS:
        raise ValueError(f"duplicate_keys must be one of {DUPLICATE_KEYS}")
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            value = bytes(value).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise JsonParseError("the bytes are not valid UTF-8 text", position=exc.start) from None
    if not isinstance(value, str):
        raise JsonParseError(f"expected JSON text, found a {type(value).__name__} value")
    if len(value) > max_bytes:
        raise JsonLimitError(f"the JSON text is larger than {max_bytes} characters")
    text = value.lstrip("﻿").strip()
    if not text:
        return None
    try:
        doc = json.loads(text, parse_float=Decimal, parse_constant=_refuse_constant,
                         object_pairs_hook=_strict_pairs if duplicate_keys == "error" else None)
    except json.JSONDecodeError as exc:
        raise JsonParseError(f"not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})", position=exc.pos) from None
    except RecursionError:
        raise JsonParseError("the JSON is nested too deeply") from None
    except ValueError as exc:                      # NaN / Infinity, a repeated key, a whole number too long for int()
        raise JsonParseError(f"not valid JSON: {exc}") from None
    if _SURROGATE_ESCAPE.search(text):
        _check_surrogates(doc)
    return doc


def is_valid(value, **options):
    """True when `parse` accepts the value (a blank value is valid: it is 'no document')."""
    try:
        parse(value, **options)
        return True
    except (JsonParseError, JsonLimitError):
        return False
