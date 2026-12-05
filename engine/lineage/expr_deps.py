"""Expression Dependency Parser (M28): what a DataFlowX expression reads.

It uses the engine's own expression parser (engine/expression.py), so the language is the same one that runs. When an expression
cannot be parsed (a half-edited mapping) a token scan still finds the names it mentions, and the result says it is approximate.
"""
import re

from .. import expression as ex
from .. import functions_ext  # noqa: F401  (registers the extra functions, so the parser knows every name the engine knows)

CONDITIONAL_FUNCS = {"IIF", "COALESCE", "NULLIF", "ISNULL", "DECODE", "IFNULL", "NVL"}
_WORD = re.compile(r"\$?[A-Za-z_][A-Za-z0-9_]*")
_STR = re.compile(r"'(?:[^']|'')*'")
_KW = {"AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE"}


def analyze(text):
    """{ok, error, fields:[names in order of first use], params:[...], literals:[...], functions:[...], kind, approximate}.
    kind: direct (just one field), constant (nothing read), conditional, calculated (everything else)."""
    out = {"ok": True, "error": None, "fields": [], "params": [], "literals": [], "functions": [], "kind": "calculated", "approximate": False, "text": text}
    if not isinstance(text, str) or not text.strip():
        out.update(ok=False, error="the expression is empty", kind="unknown")
        return out
    try:
        ast = ex.parse(text)
    except ex.ExpressionError as exc:
        return _scan(text, str(exc), out)
    for n in _ordered(ast):
        if n[0] == "field" and n[1] not in out["fields"]:
            out["fields"].append(n[1])
        elif n[0] == "param" and n[1] not in out["params"]:
            out["params"].append(n[1])
        elif n[0] == "lit" and n[1] is not None:
            out["literals"].append(n[1] if not hasattr(n[1], "as_tuple") else str(n[1]))
        elif n[0] == "call":
            if n[1] not in out["functions"]:
                out["functions"].append(n[1])
    if ast[0] == "field":
        out["kind"] = "direct"
    elif not out["fields"] and not out["params"]:
        out["kind"] = "constant"
    elif any(f in CONDITIONAL_FUNCS for f in out["functions"]):
        out["kind"] = "conditional"
    elif ast[0] == "param":
        out["kind"] = "parameter"
    return out


def _ordered(node):
    """Nodes in the order they are written (the engine's own walker visits operands in a different order for some nodes)."""
    yield node
    kind = node[0]
    if kind == "un":
        yield from _ordered(node[2])
    elif kind == "bin":
        yield from _ordered(node[2])
        yield from _ordered(node[3])
    elif kind == "isnull":
        yield from _ordered(node[1])
    elif kind == "call":
        for a in node[2]:
            yield from _ordered(a)


def _scan(text, reason, out):
    """Fallback for text the parser rejects: names that are not function calls, keywords or inside quotes."""
    stripped = _STR.sub(lambda m: " " * len(m.group(0)), text)
    for m in _WORD.finditer(stripped):
        w = m.group(0)
        after = stripped[m.end():].lstrip()
        if after.startswith("("):
            out["functions"].append(w.upper())
        elif w.startswith("$"):
            if w[1:] not in out["params"]:
                out["params"].append(w[1:])
        elif w.upper() not in _KW and w not in out["fields"]:
            out["fields"].append(w)
    out.update(ok=False, error=reason, approximate=True, kind="calculated")
    return out


def tokens(text):
    """The expression as display tokens [{t: kind, v: text}]: kinds ws, field, param, func, str, num, kw, op. Used for syntax
    highlighting; never fails (unknown characters become op tokens)."""
    res, i, n = [], 0, len(text or "")
    while i < n:
        c = text[i]
        if c.isspace():
            j = i
            while j < n and text[j].isspace():
                j += 1
            res.append({"t": "ws", "v": text[i:j]})
            i = j
        elif c == "'":
            m = _STR.match(text, i)
            j = m.end() if m else n
            res.append({"t": "str", "v": text[i:j]})
            i = j
        elif c.isdigit():
            j = i
            while j < n and (text[j].isdigit() or text[j] == "."):
                j += 1
            res.append({"t": "num", "v": text[i:j]})
            i = j
        elif c.isalpha() or c in "_$":
            m = _WORD.match(text, i)
            w = m.group(0)
            j = m.end()
            rest = text[j:].lstrip()
            if w.startswith("$"):
                kind = "param"
            elif rest.startswith("("):
                kind = "func"
            elif w.upper() in _KW:
                kind = "kw"
            else:
                kind = "field"
            res.append({"t": kind, "v": w})
            i = j
        else:
            two = text[i:i + 2]
            step = 2 if two in ("||", "<=", ">=", "<>", "!=") else 1
            res.append({"t": "op", "v": text[i:i + step]})
            i += step
    return res
