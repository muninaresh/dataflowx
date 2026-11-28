"""DataFlowX expression language: tokenizer, parser and evaluator (standard library only).

Design rules (see design document, sections 7.6 and 9.4):
  * User expressions are parsed into a typed tree and evaluated by this module.
    They are never passed to Python's eval().
  * NULL (None) propagates through operators and most functions.
  * Comparisons with NULL are unknown (None); a Filter keeps only rows where the
    condition is exactly True.
  * Unsupported functions and wrong argument counts are rejected at validation time.
"""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


class ExpressionError(Exception):
    """Raised at parse/validation time: the expression itself is wrong."""


class EvalError(Exception):
    """Raised at run time for one row: becomes a rejected record."""


_TOKEN_RE = re.compile(
    r"""\s*(?:
          (?P<num>\d+\.\d+|\d+)
         |(?P<str>'(?:[^']|'')*')
         |(?P<id>\$?[A-Za-z_][A-Za-z0-9_]*)
         |(?P<op><>|!=|<=|>=|\|\||[=<>+\-*/(),])
        )""",
    re.VERBOSE,
)
_KEYWORDS = {"AND", "OR", "NOT", "IS", "NULL", "TRUE", "FALSE"}


def _tokenize(text):
    tokens, pos = [], 0
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise ExpressionError(f"Unexpected character at position {pos}: {text[pos:pos + 10]!r}")
        pos = m.end()
        if m.group("num") is not None:
            tokens.append(("num", m.group("num")))
        elif m.group("str") is not None:
            tokens.append(("str", m.group("str")[1:-1].replace("''", "'")))
        elif m.group("id") is not None:
            ident = m.group("id")
            if not ident.startswith("$") and ident.upper() in _KEYWORDS:
                tokens.append(("kw", ident.upper()))
            else:
                tokens.append(("id", ident))
        else:
            tokens.append(("op", m.group("op")))
    return tokens


# ---------------------------------------------------------------- parser
# AST nodes are tuples:
#   ("lit", value) ("field", name) ("param", name) ("un", op, x) ("bin", op, a, b)
#   ("call", NAME, [args]) ("isnull", x, negated)

class _Parser:
    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def accept(self, kind, value):
        if self.peek() == (kind, value):
            self.i += 1
            return True
        return False

    def expect(self, kind, value):
        if not self.accept(kind, value):
            raise ExpressionError(f"Expected {value!r} but found {self.peek()[1]!r}")

    def parse(self):
        node = self.or_expr()
        if self.i != len(self.t):
            raise ExpressionError(f"Unexpected token {self.peek()[1]!r}")
        return node

    def or_expr(self):
        node = self.and_expr()
        while self.accept("kw", "OR"):
            node = ("bin", "OR", node, self.and_expr())
        return node

    def and_expr(self):
        node = self.not_expr()
        while self.accept("kw", "AND"):
            node = ("bin", "AND", node, self.not_expr())
        return node

    def not_expr(self):
        if self.accept("kw", "NOT"):
            return ("un", "NOT", self.not_expr())
        return self.comparison()

    def comparison(self):
        node = self.additive()
        kind, val = self.peek()
        if kind == "op" and val in ("=", "<>", "!=", "<", "<=", ">", ">="):
            self.take()
            return ("bin", "<>" if val == "!=" else val, node, self.additive())
        if self.accept("kw", "IS"):
            negated = self.accept("kw", "NOT")
            self.expect("kw", "NULL")
            return ("isnull", node, negated)
        return node

    def additive(self):
        node = self.mult()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-", "||"):
            op = self.take()[1]
            node = ("bin", op, node, self.mult())
        return node

    def mult(self):
        node = self.unary()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.accept("op", "-"):
            return ("un", "-", self.unary())
        return self.primary()

    def primary(self):
        kind, val = self.take()
        if kind == "num":
            return ("lit", Decimal(val) if "." in val else int(val))
        if kind == "str":
            return ("lit", val)
        if kind == "kw" and val == "NULL":
            return ("lit", None)
        if kind == "kw" and val in ("TRUE", "FALSE"):
            return ("lit", val == "TRUE")
        if kind == "id":
            if val.startswith("$"):
                return ("param", val[1:])
            if self.peek() == ("op", "("):
                self.take()
                args = []
                if not self.accept("op", ")"):
                    args.append(self.or_expr())
                    while self.accept("op", ","):
                        args.append(self.or_expr())
                    self.expect("op", ")")
                return ("call", val.upper(), args)
            return ("field", val)
        if (kind, val) == ("op", "("):
            node = self.or_expr()
            self.expect("op", ")")
            return node
        raise ExpressionError("Unexpected end of expression" if kind is None else f"Unexpected token {val!r}")


def parse(text):
    """Parse and statically validate an expression. Returns the AST."""
    if not isinstance(text, str) or not text.strip():
        raise ExpressionError("Expression is empty")
    ast = _Parser(_tokenize(text)).parse()
    _check_calls(ast)
    return ast


def _walk(node):
    yield node
    kind = node[0]
    if kind == "un":
        yield from _walk(node[2])
    elif kind == "bin":
        yield from _walk(node[2])
        yield from _walk(node[3])
    elif kind == "isnull":
        yield from _walk(node[1])
    elif kind == "call":
        for a in node[2]:
            yield from _walk(a)


def fields_in(ast):
    return {n[1] for n in _walk(ast) if n[0] == "field"}


def params_in(ast):
    return {n[1] for n in _walk(ast) if n[0] == "param"}


def _check_calls(ast):
    for n in _walk(ast):
        if n[0] == "call":
            name, nargs = n[1], len(n[2])
            if name not in FUNCTIONS:
                raise ExpressionError(f"Unknown function {name}")
            lo, hi, _, _ = FUNCTIONS[name]
            if not (lo <= nargs <= hi):
                raise ExpressionError(f"{name} takes {lo}" + ("" if lo == hi else f" to {hi}") + f" argument(s), got {nargs}")


# ------------------------------------------------------------- evaluation
def _category(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, Decimal, float)):
        return "number"
    if isinstance(v, str):
        return "str"
    if isinstance(v, datetime):  # must come before date: datetime is a subclass of date
        return "timestamp"
    if isinstance(v, date):
        return "date"
    return "other"


def _as_bool(v):
    if v is None or isinstance(v, bool):
        return v
    raise EvalError(f"Expected a boolean but got {v!r}")


def _arith(op, a, b):
    if _category(a) != "number" or _category(b) != "number":
        raise EvalError(f"Operator {op} needs numbers, got {a!r} and {b!r}")
    if isinstance(a, float) or isinstance(b, float):
        a, b = float(a), float(b)
    elif isinstance(a, Decimal) or isinstance(b, Decimal) or op == "/":
        a, b = Decimal(a), Decimal(b)
    try:
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if b == 0:
            raise EvalError("Division by zero")
        return a / b
    except InvalidOperation as exc:
        raise EvalError(f"Invalid arithmetic: {exc}")


def _compare(op, a, b):
    if _category(a) != _category(b):
        raise EvalError(f"Cannot compare {a!r} with {b!r}")
    try:
        return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError as exc:  # e.g. timestamp with and without time zone
        raise EvalError(f"Cannot compare {a!r} with {b!r}: {exc}")


def evaluate(node, row, params=None):
    params = params or {}
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "field":
        if node[1] not in row:
            raise EvalError(f"Unknown field {node[1]}")
        return row[node[1]]
    if kind == "param":
        if node[1] not in params:
            raise EvalError(f"Unknown parameter {node[1]}")
        return params[node[1]]
    if kind == "isnull":
        is_null = evaluate(node[1], row, params) is None
        return (not is_null) if node[2] else is_null
    if kind == "un":
        v = evaluate(node[2], row, params)
        if node[1] == "NOT":
            b = _as_bool(v)
            return None if b is None else (not b)
        if v is None:
            return None
        if _category(v) != "number":
            raise EvalError(f"Unary minus needs a number, got {v!r}")
        return -v
    if kind == "bin":
        op = node[1]
        if op in ("AND", "OR"):
            a = _as_bool(evaluate(node[2], row, params))
            if op == "AND" and a is False:
                return False
            if op == "OR" and a is True:
                return True
            b = _as_bool(evaluate(node[3], row, params))
            if op == "AND":
                return False if b is False else (None if a is None or b is None else True)
            return True if b is True else (None if a is None or b is None else False)
        a, b = evaluate(node[2], row, params), evaluate(node[3], row, params)
        if a is None or b is None:
            return None
        if op == "||":
            return _text(a) + _text(b)
        if op in ("+", "-", "*", "/"):
            return _arith(op, a, b)
        return _compare(op, a, b)
    if kind == "call":
        name, args = node[1], node[2]
        _, _, lazy, fn = FUNCTIONS[name]
        if lazy:
            return fn(args, row, params)
        values = [evaluate(a, row, params) for a in args]
        if any(v is None for v in values):
            return None
        try:
            return fn(*values)
        except EvalError:
            raise
        except (ValueError, TypeError, ArithmeticError) as exc:   # ArithmeticError covers division by zero, overflow and invalid decimals
            raise EvalError(f"{name}: {exc}")
    raise EvalError(f"Unsupported node {kind}")


def to_text(v):
    """Render a value as text (used by CSV output and string functions)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


_text = to_text


def _need(v, cat, fname):
    if _category(v) != cat:
        raise EvalError(f"{fname} needs a {cat}, got {v!r}")
    return v


def _round(x, n=0):
    _need(x, "number", "ROUND")
    q = Decimal(1).scaleb(-int(n))
    res = Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP)
    return int(res) if int(n) == 0 else res


def _substr(s, start, length=None):
    s = _need(s, "str", "SUBSTR")
    i = max(int(start), 1) - 1
    return s[i:] if length is None else s[i:i + int(length)]


def _lpad(s, n, pad=" "):
    s = _text(s)
    if not pad:
        raise EvalError("LPAD pad string is empty")
    n = int(n)
    return s[:n] if len(s) >= n else ((pad * n)[: n - len(s)] + s)


def _to_int(x):
    try:
        return int(Decimal(_text(x).strip()))
    except InvalidOperation:
        raise EvalError(f"TO_INTEGER: cannot convert {x!r}")


def _to_dec(x):
    try:
        return Decimal(_text(x).strip())
    except InvalidOperation:
        raise EvalError(f"TO_DECIMAL: cannot convert {x!r}")


def _to_date(x):
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    try:
        return date.fromisoformat(_text(x).strip())
    except ValueError:
        raise EvalError(f"TO_DATE: {x!r} is not an ISO date (YYYY-MM-DD)")


def _iif(args, row, params):
    cond = _as_bool(evaluate(args[0], row, params))
    return evaluate(args[1] if cond is True else args[2], row, params)


def _coalesce(args, row, params):
    for a in args:
        v = evaluate(a, row, params)
        if v is not None:
            return v
    return None


def _nullif(args, row, params):
    a, b = evaluate(args[0], row, params), evaluate(args[1], row, params)
    return None if (a is not None and b is not None and a == b) else a


# name -> (min args, max args, lazy?, implementation)
FUNCTIONS = {
    "UPPER": (1, 1, False, lambda s: _need(s, "str", "UPPER").upper()),
    "LOWER": (1, 1, False, lambda s: _need(s, "str", "LOWER").lower()),
    "TRIM": (1, 1, False, lambda s: _need(s, "str", "TRIM").strip()),
    "LENGTH": (1, 1, False, lambda s: len(_text(s))),
    "SUBSTR": (2, 3, False, _substr),
    "CONCAT": (2, 20, False, lambda *a: "".join(_text(x) for x in a)),
    "REPLACE": (3, 3, False, lambda s, a, b: _need(s, "str", "REPLACE").replace(a, b)),
    "LPAD": (2, 3, False, _lpad),
    "ABS": (1, 1, False, lambda x: abs(_need(x, "number", "ABS"))),
    "MOD": (2, 2, False, lambda a, b: _need(a, "number", "MOD") % _need(b, "number", "MOD")),
    "ROUND": (1, 2, False, _round),
    "TO_INTEGER": (1, 1, False, _to_int),
    "TO_DECIMAL": (1, 1, False, _to_dec),
    "TO_CHAR": (1, 1, False, _text),
    "TO_DATE": (1, 1, False, _to_date),
    "ADD_DAYS": (2, 2, False, lambda d, n: _to_date(d) + timedelta(days=int(n))),
    "IIF": (3, 3, True, _iif),
    "COALESCE": (1, 20, True, _coalesce),
    "NULLIF": (2, 2, True, _nullif),
    "ISNULL": (1, 1, True, lambda args, row, params: evaluate(args[0], row, params) is None),
}


# Shown in the designer's function list: (category, signature, description, example expression, its result).
# A test evaluates every example and compares it with the result written here, so the documentation cannot drift.
FUNCTION_DOCS = {
    "UPPER": ("String", "UPPER(text)", "Converts text to capital letters.", "UPPER('abc')", "'ABC'"),
    "LOWER": ("String", "LOWER(text)", "Converts text to small letters.", "LOWER('ABC')", "'abc'"),
    "TRIM": ("String", "TRIM(text)", "Removes spaces from both ends.", "TRIM('  hi ')", "'hi'"),
    "LENGTH": ("String", "LENGTH(text)", "Number of characters.", "LENGTH('abc')", "3"),
    "SUBSTR": ("String", "SUBSTR(text, start [, length])", "Part of the text; the first character is position 1. A negative start counts from the end.", "SUBSTR('abcdef', 2, 3)", "'bcd'"),
    "CONCAT": ("String", "CONCAT(a, b [, ...])", "Joins values into one text. Any empty value makes the result empty (use CONCAT_WS to skip empty values); the || operator does the same.", "CONCAT('a', 'b', 'c')", "'abc'"),
    "REPLACE": ("String", "REPLACE(text, find, replacement)", "Replaces every occurrence of one text with another.", "REPLACE('a-b', '-', '/')", "'a/b'"),
    "LPAD": ("String", "LPAD(text, length [, pad])", "Pads on the left up to a length (or cuts to that length).", "LPAD('7', 3, '0')", "'007'"),
    "ABS": ("Number", "ABS(number)", "Absolute value.", "ABS(-5)", "5"),
    "MOD": ("Number", "MOD(a, b)", "Remainder of a divided by b.", "MOD(10, 3)", "1"),
    "ROUND": ("Number", "ROUND(number [, decimals])", "Rounds half up; with no decimals the result is a whole number.", "ROUND(2.675, 2)", "2.68"),
    "TO_INTEGER": ("Conversion", "TO_INTEGER(value)", "Converts text or a number to a whole number (decimals are cut off).", "TO_INTEGER('42')", "42"),
    "TO_DECIMAL": ("Conversion", "TO_DECIMAL(value)", "Converts text or a number to an exact decimal.", "TO_DECIMAL('1.50')", "1.50"),
    "TO_CHAR": ("Conversion", "TO_CHAR(value [, format])", "Converts any value to text. For dates and timestamps give a format with YYYY YY MM MON MONTH DD DY DAY HH24 HH12 MI SS AM.", "TO_CHAR(TO_DATE('2024-03-31'), 'DD/MM/YYYY')", "'31/03/2024'"),
    "TO_DATE": ("Date and time", "TO_DATE(text [, format])", "Converts text to a date: ISO layout (2024-03-31) by default, or with format codes.", "TO_DATE('31/03/2024', 'DD/MM/YYYY')", "2024-03-31"),
    "ADD_DAYS": ("Date and time", "ADD_DAYS(date, days)", "Adds days to a date (use a negative number to go back).", "ADD_DAYS(TO_DATE('2024-01-30'), 3)", "2024-02-02"),
    "IIF": ("Conditional", "IIF(condition, if_true, if_false)", "Chooses between two values. Only the chosen branch is calculated.", "IIF(5 >= 3, 'big', 'small')", "'big'"),
    "COALESCE": ("Empty values", "COALESCE(a, b [, ...])", "The first value that is not empty.", "COALESCE(NULL, NULL, 7)", "7"),
    "NULLIF": ("Empty values", "NULLIF(a, b)", "Empty when a equals b, otherwise a.", "NULLIF(5, 5)", "NULL"),
    "ISNULL": ("Empty values", "ISNULL(value)", "True when the value is empty.", "ISNULL(NULL)", "TRUE"),
}

OPERATOR_DOCS = [
    ("Arithmetic", "+  -  *  /", "Numbers. Division gives an exact decimal."),
    ("Text", "||", "Joins text: FIRST || ' ' || LAST"),
    ("Compare", "=  <>  <  <=  >  >=", "An empty value compared with anything is unknown, which counts as not true."),
    ("Logic", "AND  OR  NOT", "Combine conditions."),
    ("Empty", "IS NULL  IS NOT NULL", "Test for an empty value: PHONE IS NULL"),
    ("Syntax", "'text'  $parameter", "Text goes in single quotes (write '' for a quote inside). $name reads a mapping parameter. $RUN_START and $RUN_DATE hold when the run started (UTC)."),
]

# The names the engine fills in for every run (see RESERVED_PARAMS in spec.py; a test keeps the two lists equal).
SYSTEM_VARIABLE_DOCS = [
    ("RUN_START", "timestamp", "The date and time the run started, in UTC. The same value for every row of a run. NOW() returns the same value."),
    ("RUN_DATE", "date", "The date the run started, in UTC. The same value for every row of a run. CURRENT_DATE() returns the same value."),
]

CATEGORY_ORDER = ["String", "Number", "Math", "Date and time", "Conversion", "Checks", "Conditional", "Empty values", "Encoding", "Errors"]


def display(v):
    """How a value is written in the documentation examples."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, str):
        return "'" + v.replace("'", "''") + "'"
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return repr(v)
    return str(v)


def describe_functions():
    """[{name, category, signature, description, example}] in a friendly order, for the designer."""
    rows = [{"name": n, "category": d[0], "signature": d[1], "description": d[2], "example": d[3] if d[4] is None else f"{d[3]} = {d[4]}"} for n, d in FUNCTION_DOCS.items()]
    return sorted(rows, key=lambda r: (CATEGORY_ORDER.index(r["category"]), r["name"]))


# The extended library (about 80 more functions). Imported last because it builds on everything above.
from . import functions_ext as _ext  # noqa: E402

_ext.register(FUNCTIONS, FUNCTION_DOCS)
AbortRun = _ext.AbortRun
