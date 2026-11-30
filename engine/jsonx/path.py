"""JSON path and field access utility (a practical JSONPath subset).

Supported syntax                                   Example
    root                                           $
    member (dot or bracket, quoted for odd names)  $.customer.id     $['first name']     $["a.b"]
    array index (negative counts from the end)     $.items[0].product     $.items[-1]
    wildcard over array elements / object values   $.items[*].product     $.items.*
    relative form (the same, without the $)        customer.address.city     items[0].product
Not supported yet, and refused with a clear JsonPathError: recursive descent (..), slices ([1:3]), filters ([?(...)]),
unions ([0,1]), script expressions.

Reading values
    get(document, path)     one value: a Match(value, type, found, path). `found` is False for a missing field or an
                            out-of-range index (value None, type "missing"); an explicit null is found with type "null".
    select(document, path)  every value a path with wildcards reaches, as a list of Match (missing ones are skipped).
    exists(document, path)  True when the path reaches a value (null counts).
Anything read below a null is missing (null-safe). Reading a field of a value that has no fields (a number, text), a member of
an array or an index of an object is a JsonStructureError, unless strict=False, which treats it as missing.

Extending: a path is a tuple of Step objects (Key, Index, Wildcard); the evaluator is a function per step type in `_APPLY`.
A new step (a slice, a filter) is a new Step class, an entry in `_APPLY` and a branch in the parser; get / select / compile_path
keep their interface.
"""
import re
from dataclasses import dataclass

from .errors import JsonPathError, JsonStructureError
from .types import kind_of

MISSING = object()
_SIMPLE_KEY = re.compile(r"^[\w\-]+$")      # letters (any script), digits, _ and -: written bare; anything else in ['quotes']
_BARE_STOP = set(".[]'\"")


@dataclass(frozen=True)
class Key:
    name: str


@dataclass(frozen=True)
class Index:
    n: int


@dataclass(frozen=True)
class Wildcard:
    pass


@dataclass(frozen=True)
class JsonPath:
    steps: tuple
    text: str = ""

    @property
    def is_definite(self):
        """True when the path names at most one value (no wildcard)."""
        return not any(isinstance(s, Wildcard) for s in self.steps)

    def __str__(self):
        return format_path(self.steps)


@dataclass(frozen=True)
class Match:
    value: object
    type: str           # a JSON kind ("integer", "text" is "string" ...), or "missing"
    found: bool
    path: str           # the concrete path that was read, for example $.items[0].product


def _render_key(name):
    return f".{name}" if _SIMPLE_KEY.match(name) else "['" + name.replace("\\", "\\\\").replace("'", "\\'") + "']"


def format_path(steps, dollar=True):
    """The canonical text of a path. With dollar=False a path that starts with a simple key has no leading $ (customer.id)."""
    out = []
    for s in steps:
        out.append(_render_key(s.name) if isinstance(s, Key) else f"[{s.n}]" if isinstance(s, Index) else "[*]")
    text = "".join(out)
    if not dollar and steps and isinstance(steps[0], Key) and _SIMPLE_KEY.match(steps[0].name):
        return text[1:]
    return "$" + text


def compile_path(text, allow_root=True):
    """Parse a path into a JsonPath. Raises JsonPathError naming the position of the problem."""
    if isinstance(text, JsonPath):
        return text
    if not isinstance(text, str):
        raise JsonPathError("a path must be text")
    s = text.strip()
    if s == "":
        raise JsonPathError("a path cannot be empty (use $ for the whole document)")
    i, steps = 0, []
    if s[0] == "$":
        i = 1
        if not allow_root and len(s) == 1:
            raise JsonPathError("the path must name a field")
    first = i == 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == "." or first:
            if c == ".":
                if s.startswith("..", i):
                    raise JsonPathError(f"recursive descent '..' is not supported (position {i})")
                i += 1
            first = False
            if i >= n:
                raise JsonPathError(f"a name is expected after '.' (position {i})")
            if s[i] == "*":
                steps.append(Wildcard())
                i += 1
                continue
            j = i
            while j < n and s[j] not in _BARE_STOP and not s[j].isspace():
                j += 1
            if j == i:
                raise JsonPathError(f"a name is expected at position {i}")
            steps.append(Key(s[i:j]))
            i = j
        elif c == "[":
            i, step = _bracket(s, i)
            steps.append(step)
        else:
            raise JsonPathError(f"unexpected {c!r} at position {i}: names are separated by '.'")
    return JsonPath(tuple(steps), text)


def _bracket(s, i):
    end = i + 1
    if end < len(s) and s[end] in "'\"":
        quote, buf, j = s[end], [], end + 1
        while j < len(s) and s[j] != quote:
            if s[j] == "\\" and j + 1 < len(s):
                j += 1
            buf.append(s[j])
            j += 1
        if j >= len(s) or j + 1 >= len(s) or s[j + 1] != "]":
            raise JsonPathError(f"a quoted name must end with {quote}] (position {i})")
        return j + 2, Key("".join(buf))
    close = s.find("]", i)
    if close < 0:
        raise JsonPathError(f"'[' at position {i} is never closed")
    body = s[i + 1:close].strip()
    if body == "*":
        return close + 1, Wildcard()
    if re.fullmatch(r"-?\d+", body):
        return close + 1, Index(int(body))
    if body.startswith("?") or ":" in body or "," in body or body.startswith("("):
        raise JsonPathError(f"filters, slices and unions are not supported (position {i})")
    raise JsonPathError(f"'[{body}]' is not an index, a * or a quoted name (position {i})")


def element_steps(text):
    """The steps of a path with wildcards removed: `$.items[*].product`, `items.product` and `$.items.product` all give the same
    steps. This is the normal form for transformations that explode an array: a field "inside" an array is addressed through
    the array's own path, and the [*] only says so."""
    return tuple(s for s in compile_path(text).steps if not isinstance(s, Wildcard))


# ----------------------------------------------------------------------------- evaluation
def _fail(strict, message, label):
    if strict:
        raise JsonStructureError(message, path=label)
    return MISSING


def _apply_key(node, step, strict, label):
    if isinstance(node, dict):
        return node.get(step.name, MISSING)
    if isinstance(node, list):
        if step.name.isdigit():                     # the older dotted form: items.0.product
            k = int(step.name)
            return node[k] if k < len(node) else MISSING
        return _fail(strict, f"this is an array: explode it, or read one position ([0]) or all ([*]), before reading '{step.name}'", label)
    return _fail(strict, f"this is a {kind_of(node)} value, which has no fields: cannot read '{step.name}'", label)


def _apply_index(node, step, strict, label):
    if isinstance(node, list):
        k = step.n if step.n >= 0 else len(node) + step.n
        return node[k] if 0 <= k < len(node) else MISSING
    return _fail(strict, f"this is {'an' if isinstance(node, (dict, list)) else 'a'} {kind_of(node)}, not an array: cannot read position [{step.n}]", label)


_APPLY = {Key: _apply_key, Index: _apply_index}


def _label(steps_done):
    return format_path(steps_done)


def resolve_steps(node, steps, strict=True):
    """Follow definite steps (no wildcard) from a node. Returns the value, MISSING, or raises JsonStructureError."""
    for i, step in enumerate(steps):
        if node is None or node is MISSING:
            return MISSING
        fn = _APPLY.get(type(step))
        if fn is None:
            raise JsonPathError("a wildcard cannot be used where one value is expected")
        node = fn(node, step, strict, _label(steps[:i]))
    return node


def get(document, path, strict=True):
    """The one value a definite path reaches. See the module notes for missing and null."""
    p = compile_path(path)
    if not p.is_definite:
        raise JsonPathError("this path has a wildcard and can reach several values: use select()", path=str(p))
    value = resolve_steps(document, p.steps, strict)
    if value is MISSING:
        return Match(None, "missing", False, str(p))
    return Match(value, kind_of(value), True, str(p))


def exists(document, path, strict=True):
    return get(document, path, strict).found if compile_path(path).is_definite else bool(select(document, path, strict))


def select(document, path, strict=True):
    """Every value the path reaches (wildcards expand), as a list of Match in document order. Missing values are skipped."""
    p = compile_path(path)
    frontier = [(document, ())]
    for step in p.steps:
        nxt = []
        for node, done in frontier:
            if node is None:
                continue
            if isinstance(step, Wildcard):
                if isinstance(node, list):
                    nxt.extend((el, done + (Index(k),)) for k, el in enumerate(node))
                elif isinstance(node, dict):
                    nxt.extend((el, done + (Key(k),)) for k, el in node.items())
                elif strict:
                    raise JsonStructureError(f"this is a {kind_of(node)} value: nothing to expand with *", path=_label(done))
                continue
            value = _APPLY[type(step)](node, step, strict, _label(done))
            if value is not MISSING:
                nxt.append((value, done + (step,)))
        frontier = nxt
    return [Match(v, kind_of(v), True, _label(done)) for v, done in frontier]
