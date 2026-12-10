"""Templates of the Web Service transformation (M33): runtime values in the address, headers, query parameters and request body.

A template is ordinary text with `{{ expression }}` placeholders. The expression is the DataFlowX expression language (engine/expression.py,
never Python's eval): an incoming field (CUSTOMER_ID), a mapping parameter ($REGION), a literal ('ACTIVE') or any function of them
(UPPER(COUNTRY), CUSTOMER_ID || '-' || COUNTRY). Examples:

    https://api.example.com/customers/{{CUSTOMER_ID}}/orders        the value is percent-encoded, so a value can never add a path segment
    Bearer env:DFX_SECRET_API_TOKEN                                 a secret reference (resolved when the request is sent, never stored)
    {{ UPPER(COUNTRY) }}

An empty (NULL) value is written as empty text. To write the two characters {{ literally use {{ '{{' }}.

JSON request bodies come in two forms, both producing a real JSON document (values are typed and escaped by the serializer, never pasted):
  * mapping   a list of  body path <- incoming field | expression | constant  rows; the document is built from the paths (customer.id, items[0].sku)
  * template  JSON text with placeholders. A placeholder that stands alone as a value keeps its TYPE ({"id": {{ID}}} sends a number when ID is a
              number); a placeholder inside a string is text ({"label": "Customer {{ID}}"}).
"""
import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import quote

from . import expression as ex
from . import jsonx
from .ops import TYPES, _coerce


class TemplateError(Exception):
    """The template itself is wrong (checked when the mapping is validated)."""


class RenderError(Exception):
    """A value could not be worked out for one row (becomes a rejected row, code WS_REQUEST)."""


# ------------------------------------------------------------------------------------------------------------- placeholders
def _placeholder(text, i):
    """(source, index after the closing }}) of the placeholder that starts at text[i] == '{{'. A placeholder ends at the first }} that is not
    inside a single-quoted string."""
    j, quoted = i + 2, False
    while j < len(text):
        if text[j] == "'":
            quoted = not quoted
        elif not quoted and text.startswith("}}", j):
            break
        j += 1
    else:
        raise TemplateError("a {{ is not closed by }}")
    source = text[i + 2:j].strip()
    if not source:
        raise TemplateError("a placeholder {{ }} is empty")
    return source, j + 2


def _split(text):
    """[('lit', text) | ('expr', source)]."""
    parts, i, lit = [], 0, []
    while i < len(text):
        if text.startswith("{{", i):
            source, end = _placeholder(text, i)
            if lit:
                parts.append(("lit", "".join(lit)))
                lit = []
            parts.append(("expr", source))
            i = end
        else:
            lit.append(text[i])
            i += 1
    if lit:
        parts.append(("lit", "".join(lit)))
    return parts


def _parse(source):
    try:
        ast = ex.parse(source)
    except ex.ExpressionError as exc:
        raise TemplateError(f"{{{{ {source} }}}}: {exc}") from None
    return ast


def _text(value):
    return "" if value is None else ex.to_text(value)


class Template:
    """Compiled text with placeholders."""

    def __init__(self, text):
        self.source = text if isinstance(text, str) else ""
        self.parts = [(k, v, _parse(v) if k == "expr" else None) for k, v in _split(self.source)]
        self.fields = set().union(*[ex.fields_in(a) for k, _, a in self.parts if k == "expr"]) if self.parts else set()
        self.params = set().union(*[ex.params_in(a) for k, _, a in self.parts if k == "expr"]) if self.parts else set()
        self.dynamic = any(k == "expr" for k, _, _ in self.parts)

    @property
    def single(self):
        return len(self.parts) == 1 and self.parts[0][0] == "expr"

    def _value(self, ast, row, params):
        try:
            return ex.evaluate(ast, row, params)
        except ex.EvalError as exc:
            raise RenderError(str(exc)) from None

    def value(self, row, params):
        """A lone placeholder keeps the type of its value; anything else is text."""
        if self.single:
            return self._value(self.parts[0][2], row, params)
        return self.text(row, params)

    def text(self, row, params, encode_data=False):
        """The text. encode_data: percent-encode values that depend on an incoming field (for an address); values that only use
        parameters and literals are the designer's own and are written as they are."""
        out = []
        for kind, value, ast in self.parts:
            if kind == "lit":
                out.append(value)
                continue
            t = _text(self._value(ast, row, params))
            out.append(quote(t, safe="") if encode_data and ex.fields_in(ast) else t)
        return "".join(out)


def check_names(template, in_fields, declared_params, label, msgs):
    """Adds a message for every field or parameter the template uses that does not exist."""
    for f in sorted(template.fields - set(in_fields)):
        msgs.append(f"{label} uses unknown field {f!r}")
    for p in sorted(template.params - set(declared_params)):
        msgs.append(f"{label} uses undeclared parameter ${p}")


def compile_url(text):
    """A Template for an address, refusing incoming fields in the scheme / host / port part: data must not decide where the request goes."""
    t = Template(text)
    in_authority, seen_scheme = True, False
    for kind, value, ast in t.parts:
        if kind == "lit":
            if in_authority:
                if "://" in value:
                    seen_scheme = True
                    value = value.split("://", 1)[1]
                if seen_scheme or value.strip():
                    if re.search(r"[/?#]", value):
                        in_authority = False
        elif in_authority and ex.fields_in(ast):
            raise TemplateError("the host part of the address cannot use an incoming field (data must not decide where a request goes); "
                                "use a mapping parameter ($NAME) there, and fields only in the path or the query")
    return t


# ------------------------------------------------------------------------------------------------------------- JSON text
def dumps(value):
    """JSON text for the values a mapping can produce (None, bool, int, float, Decimal, str, date, datetime, list, dict)."""
    out = []

    def w(v):
        if v is None:
            out.append("null")
        elif isinstance(v, bool):
            out.append("true" if v else "false")
        elif isinstance(v, int):
            out.append(str(v))
        elif isinstance(v, float):
            if v != v or v in (float("inf"), float("-inf")):
                raise RenderError("a number that is not finite cannot be sent as JSON")
            out.append(repr(v))
        elif isinstance(v, Decimal):
            if not v.is_finite():
                raise RenderError("a number that is not finite cannot be sent as JSON")
            out.append(format(v, "f"))
        elif isinstance(v, (datetime, date)):
            out.append(json.dumps(v.isoformat()))
        elif isinstance(v, str):
            out.append(json.dumps(v, ensure_ascii=False))
        elif isinstance(v, (bytes, bytearray)):
            raise RenderError("binary values cannot be sent as JSON")
        elif isinstance(v, dict):
            out.append("{")
            for i, (k, x) in enumerate(v.items()):
                out.append(("," if i else "") + json.dumps(str(k), ensure_ascii=False) + ":")
                w(x)
            out.append("}")
        elif isinstance(v, (list, tuple)):
            out.append("[")
            for i, x in enumerate(v):
                if i:
                    out.append(",")
                w(x)
            out.append("]")
        else:
            out.append(json.dumps(str(v), ensure_ascii=False))

    w(value)
    return "".join(out)


class JsonTemplate:
    """JSON text with placeholders, compiled once. render(row, params) returns the document as Python values."""

    def __init__(self, text):
        self.slots = []                           # (ast, source)
        marker = "__DFXPH_" + uuid.uuid4().hex[:8] + "_"
        self._pat = re.compile(re.escape(marker) + r"(\d+)([BS])__")   # B: a bare placeholder (keeps its type), S: inside a string (text)
        prepared, i, in_str, esc = [], 0, False, False
        while i < len(text):
            c = text[i]
            if text.startswith("{{", i):
                source, end = _placeholder(text, i)
                self.slots.append((_parse(source), source))
                token = f"{marker}{len(self.slots) - 1}{'S' if in_str else 'B'}__"
                prepared.append(token if in_str else f'"{token}"')
                i = end
                continue
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            prepared.append(c)
            i += 1
        try:
            doc = json.loads("".join(prepared), parse_float=Decimal)
        except json.JSONDecodeError as exc:
            raise TemplateError(f"the body is not valid JSON ({exc.msg}, line {exc.lineno}, column {exc.colno}); a placeholder may stand where a value is expected") from None
        self.tree = self._tree(doc)
        self.fields = set().union(*[ex.fields_in(a) for a, _ in self.slots]) if self.slots else set()
        self.params = set().union(*[ex.params_in(a) for a, _ in self.slots]) if self.slots else set()

    def _string(self, s):
        whole = self._pat.fullmatch(s)
        if whole and whole.group(2) == "B":              # only a placeholder the user wrote WITHOUT quotes keeps its type
            return ("slot", int(whole.group(1)))
        if not self._pat.search(s):
            return ("const", s)
        parts, pos = [], 0
        for m in self._pat.finditer(s):
            if m.start() > pos:
                parts.append(s[pos:m.start()])
            parts.append(int(m.group(1)))
            pos = m.end()
        if pos < len(s):
            parts.append(s[pos:])
        return ("interp", parts)

    def _tree(self, v):
        if isinstance(v, str):
            return self._string(v)
        if isinstance(v, dict):
            return ("obj", [(self._string(k), self._tree(x)) for k, x in v.items()])
        if isinstance(v, list):
            return ("arr", [self._tree(x) for x in v])
        return ("const", v)

    def render(self, row, params):
        vals = []
        for ast, _ in self.slots:
            try:
                vals.append(ex.evaluate(ast, row, params))
            except ex.EvalError as exc:
                raise RenderError(str(exc)) from None

        def text_of(node):
            kind = node[0]
            if kind == "const":
                return node[1]
            if kind == "slot":
                return _text(vals[node[1]])
            return "".join(p if isinstance(p, str) else _text(vals[p]) for p in node[1])

        def build(node):
            kind = node[0]
            if kind == "const":
                return node[1]
            if kind == "slot":
                return vals[node[1]]
            if kind == "interp":
                return text_of(node)
            if kind == "obj":
                out = {}
                for k, x in node[1]:
                    key = text_of(k)
                    if key in out:
                        raise RenderError(f"the body would contain the key {key!r} twice")
                    out[key] = build(x)
                return out
            return [build(x) for x in node[1]]

        return build(self.tree)


# ------------------------------------------------------------------------------------------------------------- mapped body
BODY_KINDS = ("field", "expression", "constant")


def _path_steps(path):
    try:
        compiled = jsonx.compile_path(path)
    except jsonx.JsonPathError as exc:
        raise TemplateError(f"body path {path!r}: {exc.message}") from None
    steps = compiled.steps
    if not steps or not compiled.is_definite:
        raise TemplateError(f"body path {path!r} must name one place, for example customer.id or items[0].sku (no wildcards)")
    if not isinstance(steps[0], jsonx.Key):
        raise TemplateError(f"body path {path!r} must start with a name: the body is a JSON object")
    for s in steps:
        if isinstance(s, jsonx.Index) and s.n < 0:
            raise TemplateError(f"body path {path!r}: negative array positions cannot be used to build a body")
        if isinstance(s, jsonx.Index) and s.n > 999:
            raise TemplateError(f"body path {path!r}: array positions above 999 are not supported")
    return steps


def _place(root, steps, value, path):
    node = root
    for k, step in enumerate(steps):
        last = k == len(steps) - 1
        nxt = None if last else steps[k + 1]
        if isinstance(step, jsonx.Key):
            if not isinstance(node, dict):
                raise TemplateError(f"body path {path!r} conflicts with another path (a value is both an object and an array)")
            if last:
                if step.name in node:
                    raise TemplateError(f"body path {path!r} is used twice or overlaps another path")
                node[step.name] = value
            else:
                child = node.get(step.name)
                if child is None:
                    child = node[step.name] = {} if isinstance(nxt, jsonx.Key) else []
                elif not isinstance(child, (dict, list)):
                    raise TemplateError(f"body path {path!r} overlaps another path")
                node = child
        else:
            if not isinstance(node, list):
                raise TemplateError(f"body path {path!r} conflicts with another path")
            while len(node) <= step.n:
                node.append(None)
            if last:
                if node[step.n] is not None:
                    raise TemplateError(f"body path {path!r} is used twice or overlaps another path")
                node[step.n] = value
            else:
                child = node[step.n]
                if child is None:
                    child = node[step.n] = {} if isinstance(nxt, jsonx.Key) else []
                elif not isinstance(child, (dict, list)):
                    raise TemplateError(f"body path {path!r} overlaps another path")
                node = child


class _Slot:
    __slots__ = ("i",)

    def __init__(self, i):
        self.i = i


class MappedBody:
    """A body built from rows [{path, kind: field|expression|constant, field | expr | value, type, skip_null}]."""

    def __init__(self, rows, in_fields, declared_params, msgs, flat=False):
        self.items, self.fields, self.params = [], set(), set()
        self.flat = flat
        shell = {}
        for n, r in enumerate(rows or [], 1):
            label = f"request body row {n}"
            if not isinstance(r, dict):
                msgs.append(f"{label} must be an object")
                continue
            path, kind = r.get("path"), r.get("kind", "field")
            if not isinstance(path, str) or not path.strip():
                msgs.append(f"{label} needs a body field name (path)")
                continue
            if kind not in BODY_KINDS:
                msgs.append(f"{label}: kind must be one of {BODY_KINDS}")
                continue
            typ = r.get("type", "auto")
            if typ != "auto" and typ not in TYPES:
                msgs.append(f"{label}: type must be 'auto' or one of {TYPES}")
                continue
            ast = const = None
            if kind == "field":
                f = r.get("field")
                if not f:
                    msgs.append(f"{label} ({path}) needs an incoming field")
                    continue
                if f not in in_fields:
                    msgs.append(f"{label} ({path}) uses unknown field {f!r}")
                    continue
                ast = ("field", f)
                self.fields.add(f)
            elif kind == "expression":
                try:
                    ast = ex.parse(r.get("expr"))
                except ex.ExpressionError as exc:
                    msgs.append(f"{label} ({path}) expression: {exc}")
                    continue
                for f in sorted(ex.fields_in(ast) - set(in_fields)):
                    msgs.append(f"{label} ({path}) uses unknown field {f!r}")
                for p in sorted(ex.params_in(ast) - set(declared_params)):
                    msgs.append(f"{label} ({path}) uses undeclared parameter ${p}")
                self.fields |= ex.fields_in(ast)
                self.params |= ex.params_in(ast)
            else:
                const = r.get("value")
                if const is not None and not isinstance(const, (str, int, float, bool)):
                    msgs.append(f"{label} ({path}): a constant must be text, a number or true / false")
                    continue
            try:
                if flat:
                    if "." in path or "[" in path:
                        raise TemplateError(f"form field name {path!r} cannot contain . or [ ]")
                    if path in shell:
                        raise TemplateError(f"form field {path!r} is used twice")
                    shell[path] = None
                    steps = (path,)
                else:
                    steps = _path_steps(path)
                    _place(shell, steps, _Slot(0), path)
            except TemplateError as exc:
                msgs.append(str(exc))
                continue
            self.items.append((path, steps, kind, ast, const, typ, bool(r.get("skip_null"))))

    def render(self, row, params):
        """The body: a dict for JSON, or a list of (name, text) pairs for a form."""
        doc, pairs = {}, []
        for path, steps, kind, ast, const, typ, skip in self.items:
            try:
                v = const if kind == "constant" else ex.evaluate(ast, row, params)
                if typ != "auto" and v is not None:
                    v = _coerce(v, typ)
            except ex.EvalError as exc:
                raise RenderError(f"{path}: {exc}") from None
            if v is None and skip:
                continue
            if self.flat:
                pairs.append((path, "" if v is None else ex.to_text(v)))
            else:
                _place(doc, steps, v, path)
        return pairs if self.flat else doc
