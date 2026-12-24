"""Variable typing, ${name} templates and lossless JSON persistence of run state."""
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from ..expression import to_text

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_TEMPLATE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def template_names(text):
    return set(_TEMPLATE.findall(str(text or "")))


def render(text, variables):
    """Replace ${name} by the variable's text. An unknown name is left as written (an error message must never fail to be built)."""
    return _TEMPLATE.sub(lambda m: show(variables[m.group(1)]) if m.group(1) in variables else m.group(0), str(text or ""))


def show(v):
    if isinstance(v, (list, dict)):
        return json.dumps(v, default=to_text)
    return to_text(v)


MAX_TEXT = 1_000_000
_TAGS = ("$dec", "$ts", "$date", "$lit")


class TooBig(Exception):
    pass


def cast(value, kind, name="value"):
    """Convert a value to a declared variable type; raises ValueError with a readable message. None stays None."""
    if value is None or (value == "" and kind not in ("string", "array")):
        return None
    try:
        if kind == "string":
            text = show(value)
            if "\x00" in text or len(text) > MAX_TEXT:
                raise TooBig(f"{name}: a text value cannot contain the NUL character or be longer than {MAX_TEXT} characters")
            return text
        if kind == "integer":
            if isinstance(value, bool):
                raise ValueError
            d = Decimal(str(value).strip())
            if d != d.to_integral_value():
                raise ValueError
            return int(d)
        if kind == "decimal":
            if isinstance(value, bool):
                raise ValueError
            d = Decimal(str(value).strip())
            if not d.is_finite():
                raise ValueError
            return d
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            t = str(value).strip().lower()
            if t in ("true", "false"):
                return t == "true"
            raise ValueError
        if kind == "array":
            if isinstance(value, str):
                value = json.loads(value) if value.strip() else []
            if not isinstance(value, list):
                raise ValueError
            return value
    except TooBig as exc:
        raise ValueError(str(exc))
    except (ValueError, InvalidOperation, ArithmeticError):
        raise ValueError(f"{name}: {show(value)!r} is not a valid {kind}")
    raise ValueError(f"{name}: unknown type {kind!r}")


def encode(v):
    if isinstance(v, Decimal):
        return {"$dec": str(v)}
    if isinstance(v, datetime):
        return {"$ts": v.isoformat()}
    if isinstance(v, date):
        return {"$date": v.isoformat()}
    if isinstance(v, dict):
        out = {k: encode(x) for k, x in v.items()}
        return {"$lit": out} if len(v) == 1 and next(iter(v)) in _TAGS else out      # user data shaped like a tag
    if isinstance(v, (list, tuple)):
        return [encode(x) for x in v]
    return v


def decode(v):
    if isinstance(v, dict):
        if len(v) == 1:
            if "$lit" in v:
                return {k: decode(x) for k, x in v["$lit"].items()}
            if "$dec" in v:
                return Decimal(v["$dec"])
            if "$ts" in v:
                return datetime.fromisoformat(v["$ts"])
            if "$date" in v:
                return date.fromisoformat(v["$date"])
        return {k: decode(x) for k, x in v.items()}
    if isinstance(v, list):
        return [decode(x) for x in v]
    return v


def plain(v):
    """A JSON-friendly copy for results and logs (decimals and dates as text)."""
    return json.loads(json.dumps(v, default=to_text))
