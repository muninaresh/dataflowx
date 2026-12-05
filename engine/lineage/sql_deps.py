"""SQL Dependency Parser (M28): which physical columns supply one output column of a SELECT statement.

Pure Python, no database: it only reads the text of a source override (or a Lookup override). It understands SELECT lists with
expressions and aliases, table aliases, JOIN ... ON / USING, WHERE, GROUP BY, HAVING, CTEs (WITH), nested queries in FROM, scalar and
IN / EXISTS subqueries, and UNION / INTERSECT / EXCEPT. When something cannot be resolved (SELECT * over a table whose columns are
unknown and several tables are joined, a table function, a syntax this parser does not know) the column is reported in `unresolved`
and nothing is invented.

Public entry: column_lineage(sql, column) -> dict (see its docstring).
"""
import re
from functools import lru_cache

MAX_DEPTH = 40

_AGG = {"SUM", "COUNT", "MIN", "MAX", "AVG", "STDDEV", "STDDEV_POP", "STDDEV_SAMP", "VARIANCE", "VAR_POP", "VAR_SAMP", "STRING_AGG",
        "ARRAY_AGG", "GROUP_CONCAT", "LISTAGG", "BOOL_AND", "BOOL_OR", "MEDIAN", "ANY_VALUE", "JSON_AGG", "JSONB_AGG"}
_COND_FUNCS = {"COALESCE", "NULLIF", "IIF", "IFNULL", "NVL", "DECODE", "GREATEST", "LEAST", "IF"}
_SKIP_WORDS = {"CASE", "WHEN", "THEN", "ELSE", "END", "AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "ILIKE", "BETWEEN", "EXISTS", "ANY", "ALL", "SOME",
               "DISTINCT", "TRUE", "FALSE", "ASC", "DESC", "NULLS", "FIRST", "LAST", "OVER", "PARTITION", "BY", "ORDER", "ROWS", "RANGE", "UNBOUNDED",
               "PRECEDING", "FOLLOWING", "CURRENT", "ROW", "CURRENT_DATE", "CURRENT_TIMESTAMP", "CURRENT_TIME", "LOCALTIME", "LOCALTIMESTAMP", "FILTER",
               "WITHIN", "GROUP", "SEPARATOR", "COLLATE", "ESCAPE", "AT", "TIME", "ZONE", "IGNORE", "RESPECT", "SIMILAR", "TO", "ONLY", "AS", "FROM"}
_CLAUSE = {"FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT", "MINUS", "WINDOW", "FETCH", "QUALIFY"}
_JOIN_WORDS = {"JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "NATURAL", "OUTER", "STRAIGHT_JOIN"}
_NOT_ALIAS = _CLAUSE | _JOIN_WORDS | {"ON", "USING", "SELECT", "WITH", "AS", "SET", "VALUES", "LATERAL", "WHEN", "THEN", "ELSE", "END", "AND", "OR", "NOT",
                                      "IN", "IS", "NULL", "LIKE", "BETWEEN", "OVER", "DISTINCT", "ASC", "DESC", "FOR", "INTO"}


class SqlParseError(Exception):
    """The statement is not something this parser understands. The message is shown to the user as the reason."""


# ------------------------------------------------------------------------------------------------ tokens
class Tok:
    __slots__ = ("kind", "val", "start", "end", "quoted")

    def __init__(self, kind, val, start, end, quoted=False):
        self.kind, self.val, self.start, self.end, self.quoted = kind, val, start, end, quoted

    def up(self):
        return self.val.upper() if self.kind == "id" and not self.quoted else None

    def __repr__(self):
        return f"{self.kind}:{self.val}"


_NUM = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+")
_ID = re.compile(r"[A-Za-z_\u0080-￿][A-Za-z0-9_$\u0080-￿]*")
_OPS = ("<=>", "||", "<>", "!=", "<=", ">=", "::", "->>", "->", "=>", ":=")


def tokenize(sql):
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith("--", i) or c == "#":
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise SqlParseError("a /* comment is never closed")
            i = j + 2
        elif c == "'":
            j = i + 1
            while True:
                if j >= n:
                    raise SqlParseError("a string literal is never closed")
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(Tok("str", sql[i + 1:j].replace("''", "'"), i, j + 1))
            i = j + 1
        elif c in '"`[':
            close = {'"': '"', "`": "`", "[": "]"}[c]
            j = sql.find(close, i + 1)
            if j < 0:
                raise SqlParseError(f"a quoted name ({c}) is never closed")
            out.append(Tok("id", sql[i + 1:j], i, j + 1, quoted=True))
            i = j + 1
        elif c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            m = _NUM.match(sql, i)
            out.append(Tok("num", m.group(0), i, m.end()))
            i = m.end()
        elif c == "$" and re.match(r"\$([A-Za-z_]\w*)?\$", sql[i:]):
            tag = re.match(r"\$([A-Za-z_]\w*)?\$", sql[i:]).group(0)
            j = sql.find(tag, i + len(tag))
            if j < 0:
                raise SqlParseError("a dollar-quoted string is never closed")
            out.append(Tok("str", sql[i + len(tag):j], i, j + len(tag)))
            i = j + len(tag)
        elif c.isalpha() or c == "_" or ord(c) > 127:
            m = _ID.match(sql, i)
            out.append(Tok("id", m.group(0), i, m.end()))
            i = m.end()
        elif c in ":@" and i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_"):   # a bind parameter such as :name or @name
            m = _ID.match(sql, i + 1)
            out.append(Tok("param", m.group(0), i, m.end()))
            i = m.end()
        else:
            for op in _OPS:
                if sql.startswith(op, i):
                    out.append(Tok("op", op, i, i + len(op)))
                    i += len(op)
                    break
            else:
                out.append(Tok("op", c, i, i + 1))
                i += 1
    return out


def _match(toks, i):
    """Index of the ')' that closes the '(' at toks[i]."""
    depth = 0
    for j in range(i, len(toks)):
        if toks[j].kind == "op":
            if toks[j].val == "(":
                depth += 1
            elif toks[j].val == ")":
                depth -= 1
                if depth == 0:
                    return j
    raise SqlParseError("a bracket '(' is never closed")


def _split_top(toks, sep=","):
    parts, cur, depth = [], [], 0
    for t in toks:
        if t.kind == "op" and t.val in "([":
            depth += 1
        elif t.kind == "op" and t.val in ")]":
            depth -= 1
        if depth == 0 and t.kind == "op" and t.val == sep:
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    parts.append(cur)
    return parts


# ------------------------------------------------------------------------------------------------ statement structure
class Source:
    def __init__(self, kind, name=None, alias=None, query=None, join_type=None, on=None, using=None):
        self.kind, self.name, self.alias, self.query = kind, name, alias, query      # kind: table | subquery | cte | other
        self.join_type, self.on, self.using = join_type, on or [], using or []

    @property
    def label(self):
        return (self.alias or self.name or "").lower()


class Item:
    def __init__(self, toks, alias, star):
        self.toks, self.alias, self.star = toks, alias, star          # star: None, "*" or the qualifier of "t.*"


class Select:
    def __init__(self):
        self.items, self.sources, self.where, self.group, self.having = [], [], [], [], []
        self.query_text = ""


class SetOp:
    def __init__(self, parts, ops):
        self.parts, self.ops = parts, ops                            # parts: Select | Query


class Query:
    def __init__(self, body, ctes):
        self.body, self.ctes = body, ctes                            # ctes: {lower name: Query}


class _P:
    def __init__(self, toks, sql):
        self.t, self.sql, self.i = toks, sql, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def up(self, k=0):
        t = self.peek(k)
        return t.up() if t else None

    def at_op(self, v, k=0):
        t = self.peek(k)
        return bool(t and t.kind == "op" and t.val == v)

    def take(self):
        t = self.t[self.i]
        self.i += 1
        return t


def parse(sql):
    toks = tokenize(sql)
    if not toks:
        raise SqlParseError("the SQL is empty")
    p = _P(toks, sql)
    q = _query(p, {})
    if p.i < len(toks) and not (p.at_op(";")):
        raise SqlParseError(f"unexpected {toks[p.i].val!r} after the statement")
    return q


def _query(p, outer_ctes):
    ctes = dict(outer_ctes)
    if p.up() == "WITH":
        p.take()
        if p.up() == "RECURSIVE":
            p.take()
        while True:
            name = p.take()
            if name.kind != "id":
                raise SqlParseError("a WITH clause needs a name")
            cols = None
            if p.at_op("("):
                j = _match(p.t, p.i)
                cols = [x[0].val for x in _split_top(p.t[p.i + 1:j]) if x]
                p.i = j + 1
            if p.up() != "AS":
                raise SqlParseError(f"expected AS after the name of the WITH query {name.val!r}")
            p.take()
            if p.up() in ("MATERIALIZED", "NOT"):
                while p.up() in ("MATERIALIZED", "NOT"):
                    p.take()
            if not p.at_op("("):
                raise SqlParseError("expected '(' after AS in a WITH clause")
            j = _match(p.t, p.i)
            sub = _P(p.t[p.i + 1:j], p.sql)
            cq = _query(sub, ctes)
            cq.col_names = cols
            ctes[name.val.lower()] = cq
            p.i = j + 1
            if p.at_op(","):
                p.take()
                continue
            break
    body = _set_expr(p, ctes)
    while p.up() in ("ORDER", "LIMIT", "OFFSET", "FETCH"):         # trailing clauses do not change where a column comes from
        _skip_clause(p)
    q = Query(body, ctes)
    return q


def _skip_clause(p):
    p.take()
    depth = 0
    while p.i < len(p.t):
        t = p.t[p.i]
        if t.kind == "op" and t.val == "(":
            depth += 1
        elif t.kind == "op" and t.val == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and t.up() in ("UNION", "INTERSECT", "EXCEPT", "MINUS") or (depth == 0 and t.kind == "op" and t.val == ";"):
            break
        p.i += 1


def _set_expr(p, ctes):
    parts, ops = [_select_core(p, ctes)], []
    while p.up() in ("UNION", "INTERSECT", "EXCEPT", "MINUS"):
        op = p.take().up()
        if p.up() in ("ALL", "DISTINCT"):
            op += " " + p.take().up()
        ops.append(op)
        parts.append(_select_core(p, ctes))
    return parts[0] if len(parts) == 1 else SetOp(parts, ops)


def _select_core(p, ctes):
    if p.at_op("("):
        j = _match(p.t, p.i)
        sub = _P(p.t[p.i + 1:j], p.sql)
        q = _query(sub, ctes)
        p.i = j + 1
        return q
    if p.up() != "SELECT":
        raise SqlParseError(f"expected SELECT but found {p.peek().val!r}" if p.peek() else "the statement ends too early")
    sel = Select()
    start = p.take().start
    while p.up() in ("DISTINCT", "ALL", "STRAIGHT_JOIN", "SQL_CALC_FOUND_ROWS"):
        p.take()
        if p.up() == "ON":                                           # DISTINCT ON (...) keeps its columns as context only
            p.take()
            if p.at_op("("):
                p.i = _match(p.t, p.i) + 1
    if p.up() == "TOP":
        p.take()
        if p.peek() and p.peek().kind == "num":
            p.take()
    body = _until(p, _CLAUSE)
    sel.items = [_item(x) for x in _split_top(body) if x]
    if not sel.items:
        raise SqlParseError("the SELECT list is empty")
    if p.up() == "FROM":
        p.take()
        sel.sources = _from(p, ctes)
    if p.up() == "WHERE":
        p.take()
        sel.where = _until(p, _CLAUSE)
    if p.up() == "GROUP":
        p.take()
        if p.up() == "BY":
            p.take()
        sel.group = _until(p, _CLAUSE)
    if p.up() == "HAVING":
        p.take()
        sel.having = _until(p, _CLAUSE)
    if p.up() == "WINDOW":
        p.take()
        _until(p, _CLAUSE - {"WINDOW"})
    if p.up() == "QUALIFY":
        p.take()
        sel.where = sel.where + ([] if not sel.where else [Tok("id", "AND", 0, 0)]) + _until(p, _CLAUSE)
    sel.query_text = p.sql[start:p.peek().start if p.peek() else len(p.sql)].strip()
    sel.ctes = ctes
    return sel


def _until(p, stops):
    out, depth = [], 0
    while p.i < len(p.t):
        t = p.t[p.i]
        if t.kind == "op" and t.val == "(":
            depth += 1
        elif t.kind == "op" and t.val == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (t.up() in stops or (t.kind == "op" and t.val == ";")):
            break
        out.append(t)
        p.i += 1
    return out


def _item(toks):
    if len(toks) == 1 and toks[0].kind == "op" and toks[0].val == "*":
        return Item(toks, None, "*")
    if len(toks) == 3 and toks[1].val == "." and toks[2].kind == "op" and toks[2].val == "*":
        return Item(toks, None, toks[0].val.lower())
    if len(toks) >= 3 and toks[-2].up() == "AS" and toks[-1].kind in ("id", "str"):
        return Item(toks[:-2], toks[-1].val, None)
    if len(toks) >= 2 and toks[-1].kind == "id" and (toks[-1].quoted or toks[-1].up() not in _NOT_ALIAS | _SKIP_WORDS):
        prev = toks[-2]
        if not (prev.kind == "op" and prev.val in ".+-*/%|=<>(,:") and not (prev.kind == "op" and prev.val in ("||", "::", "<>", "<=", ">=", "!=")):
            if not (prev.up() in ("AND", "OR", "NOT", "IS", "IN", "LIKE", "BETWEEN", "THEN", "ELSE", "WHEN", "CASE", "DISTINCT", "BY")):
                return Item(toks[:-1], toks[-1].val, None)
    return Item(toks, None, None)


def _from(p, ctes):
    sources = []
    while True:
        sources.extend(_table_with_joins(p, ctes))
        if p.at_op(","):
            p.take()
            continue
        break
    return sources


def _table_with_joins(p, ctes):
    out = [_table_ref(p, ctes, None)]
    while True:
        words = []
        while p.up() in _JOIN_WORDS and p.up() != "JOIN":
            words.append(p.take().up())
        if p.up() == "JOIN":
            p.take()
            jt = " ".join(words + ["JOIN"]).strip()
            src = _table_ref(p, ctes, jt)
            if p.up() == "ON":
                p.take()
                src.on = _on_cond(p)
            elif p.up() == "USING":
                p.take()
                j = _match(p.t, p.i)
                src.using = [x[0].val for x in _split_top(p.t[p.i + 1:j]) if x]
                p.i = j + 1
            out.append(src)
            continue
        if words:
            raise SqlParseError(f"expected JOIN after {' '.join(words)}")
        break
    return out


def _on_cond(p):
    out, depth = [], 0
    while p.i < len(p.t):
        t = p.t[p.i]
        if t.kind == "op" and t.val == "(":
            depth += 1
        elif t.kind == "op" and t.val == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (t.up() in _CLAUSE or t.up() in _JOIN_WORDS or t.up() == "USING" or (t.kind == "op" and t.val in (",", ";"))):
            break
        out.append(t)
        p.i += 1
    return out


def _alias(p):
    if p.up() == "AS":
        p.take()
        return p.take().val
    t = p.peek()
    if t and t.kind == "id" and (t.quoted or t.up() not in _NOT_ALIAS):
        p.take()
        return t.val
    return None


def _table_ref(p, ctes, join_type):
    if p.up() == "LATERAL":
        p.take()
    if p.at_op("("):
        j = _match(p.t, p.i)
        inner = p.t[p.i + 1:j]
        if inner and inner[0].up() in ("SELECT", "WITH") or (inner and inner[0].kind == "op" and inner[0].val == "("):
            q = _query(_P(inner, p.sql), ctes)
            p.i = j + 1
            alias = _alias(p)
            if p.at_op("("):                                          # derived column list
                q.col_names = [x[0].val for x in _split_top(p.t[p.i + 1:_match(p.t, p.i)]) if x]
                p.i = _match(p.t, p.i) + 1
            return Source("subquery", alias=alias, query=q, join_type=join_type)
        sub = _P(inner, p.sql)                                        # a bracketed join
        srcs = _table_with_joins(sub, ctes)
        p.i = j + 1
        alias = _alias(p)
        first = srcs[0]
        first.extra = srcs[1:]
        return first if len(srcs) == 1 else Source("group", alias=alias, query=srcs, join_type=join_type)
    t = p.peek()
    if t is None or t.kind != "id":
        raise SqlParseError("expected a table name" + (f" but found {t.val!r}" if t else ""))
    parts = [p.take().val]
    while p.at_op(".") and p.peek(1) and p.peek(1).kind == "id":
        p.take()
        parts.append(p.take().val)
    if p.at_op("("):                                                  # a table function such as generate_series(...)
        j = _match(p.t, p.i)
        p.i = j + 1
        return Source("other", name=".".join(parts) + "(...)", alias=_alias(p), join_type=join_type)
    name = ".".join(parts)
    alias = _alias(p)
    if p.at_op("(") :
        j = _match(p.t, p.i)
        p.i = j + 1
    if len(parts) == 1 and parts[0].lower() in ctes:
        return Source("cte", name=parts[0], alias=alias, query=ctes[parts[0].lower()], join_type=join_type)
    return Source("table", name=name, alias=alias, join_type=join_type)


# ------------------------------------------------------------------------------------------------ expression references
class Expr:
    """What an expression reads: refs [(qualifier or None, name)], subqueries [Query], and how it is built."""

    def __init__(self):
        self.refs, self.subs, self.stars = [], [], []
        self.has_agg = self.has_window = self.has_case = self.has_cond_func = self.has_literal = self.has_func = self.has_op = False
        self.params = []


def analyze_expr(toks, ctes):
    e = Expr()
    _walk(toks, e, ctes)
    return e


def _walk(toks, e, ctes):
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t.kind in ("num", "str"):
            e.has_literal = True
            i += 1
            continue
        if t.kind == "param":
            e.params.append(t.val)
            i += 1
            continue
        if t.kind == "op":
            if t.val == "(":
                j = _match(toks, i)
                inner = toks[i + 1:j]
                if inner and inner[0].up() in ("SELECT", "WITH"):
                    e.subs.append(_query(_P(inner, ""), ctes))
                    _bind_text(e.subs[-1], inner)
                else:
                    _walk(inner, e, ctes)
                i = j + 1
                continue
            if t.val == "::":
                e.has_func = True
                i += 2
                if i < n and toks[i].kind == "op" and toks[i].val == "(":
                    i = _match(toks, i) + 1
                continue
            if t.val in "+-*/%||=<>!" or t.val in ("||", "<>", "<=", ">=", "!="):
                e.has_op = True
            i += 1
            continue
        up = t.up()
        nxt = toks[i + 1] if i + 1 < n else None
        if up in ("INTERVAL",):
            i += 1
            if i < n and toks[i].kind == "str":
                i += 1
                if i < n and toks[i].kind == "id":
                    i += 1
            continue
        if up == "CASE":
            e.has_case = True
            i += 1
            continue
        if up in _SKIP_WORDS and not (nxt and nxt.kind == "op" and nxt.val == "." ):
            i += 1
            continue
        # identifier chain: a.b.c   (a function when a "(" follows)
        chain, j = [t], i
        while j + 2 < n + 0 and toks[j + 1].kind == "op" and toks[j + 1].val == "." and j + 2 < n and (toks[j + 2].kind == "id" or (toks[j + 2].kind == "op" and toks[j + 2].val == "*")):
            chain.append(toks[j + 2])
            j += 2
        after = toks[j + 1] if j + 1 < n else None
        if after is not None and after.kind == "op" and after.val == "(" and chain[-1].kind == "id":
            fname = chain[-1].up() or chain[-1].val.upper()
            close = _match(toks, j + 1)
            inner = toks[j + 2:close]
            e.has_func = True
            if fname in _AGG:
                e.has_agg = True
            if fname in _COND_FUNCS:
                e.has_cond_func = True
            if fname in ("CAST", "TRY_CAST", "SAFE_CAST", "CONVERT"):
                depth, cut = 0, None
                for k, x in enumerate(inner):
                    if x.kind == "op" and x.val == "(":
                        depth += 1
                    elif x.kind == "op" and x.val == ")":
                        depth -= 1
                    elif depth == 0 and x.up() == "AS":
                        cut = k
                        break
                if fname == "CONVERT" and cut is None:                # CONVERT(type, expr) in T-SQL / CONVERT(expr, type) in MySQL
                    parts = _split_top(inner)
                    cut = None
                    inner = [x for part in parts[1:] for x in part] if len(parts) > 1 else inner
                _walk(inner[:cut] if cut is not None else inner, e, ctes)
            elif fname in ("EXTRACT", "DATE_PART", "DATE_TRUNC", "DATEADD", "DATEDIFF", "TIMESTAMPDIFF", "TIMESTAMPADD") and inner:
                k = 1 if inner[0].kind == "id" else 0
                if k and len(inner) > 1 and inner[1].kind == "op" and inner[1].val == ",":
                    k = 2
                _walk(inner[k:], e, ctes)
            else:
                _walk(inner, e, ctes)
            i = close + 1
            if i < n and toks[i].up() in ("FILTER",) and i + 1 < n and toks[i + 1].val == "(":
                i2 = _match(toks, i + 1)
                _walk(toks[i + 2:i2], e, ctes)
                i = i2 + 1
            if i < n and toks[i].up() == "OVER":
                e.has_window = True
                i += 1
                if i < n and toks[i].kind == "op" and toks[i].val == "(":
                    j2 = _match(toks, i)
                    _walk(toks[i + 1:j2], e, ctes)
                    i = j2 + 1
                elif i < n and toks[i].kind == "id":
                    i += 1
            continue
        if chain[-1].kind == "op":                                    # t.*  inside an expression such as COUNT(t.*)
            e.stars.append(chain[0].val.lower())
        elif len(chain) == 1 and chain[0].up() in ("NULL", "TRUE", "FALSE"):
            pass
        elif len(chain) == 1 and chain[0].up() in ("CURRENT_DATE", "CURRENT_TIMESTAMP", "CURRENT_TIME", "LOCALTIME", "LOCALTIMESTAMP", "SYSDATE", "NOW"):
            e.has_func = True
        else:
            qual = chain[-2].val if len(chain) >= 2 else None
            e.refs.append((qual, chain[-1].val))
        i = j + 1


def _bind_text(query, toks):
    query.text = (toks[0].start, toks[-1].end)


# ------------------------------------------------------------------------------------------------ resolution
class Result:
    def __init__(self):
        self.columns = []         # [{table, column, alias, assumed}] physical columns the value comes from
        self.context = []         # [{clause, text, columns:[...]}]
        self.tables = []          # [{name, alias, join_type, on}]
        self.unresolved = []
        self.expression = None
        self.kind = None
        self.alias = None
        self.select_text = None
        self.flags = set()
        self.chain = []           # [{alias, expression, kind}] the SELECT items followed, outermost first (a column read through a subquery / CTE has several)

    def add_col(self, table, column, alias=None, assumed=False):
        key = (table.lower(), column.lower())
        if not any((c["table"].lower(), c["column"].lower()) == key for c in self.columns):
            self.columns.append({"table": table, "column": column, "alias": alias, "assumed": assumed})

    def merge(self, other, as_context=False):
        for c in other.columns:
            self.add_col(c["table"], c["column"], c.get("alias"), c.get("assumed", False))
        for c in other.context:
            if c not in self.context:
                self.context.append(c)
        for t in other.tables:
            if t not in self.tables:
                self.tables.append(t)
        for u in other.unresolved:
            if u not in self.unresolved:
                self.unresolved.append(u)
        self.flags |= other.flags
        for c in other.chain:
            if c not in self.chain:
                self.chain.append(c)


class _Ctx:
    def __init__(self, sql):
        self.sql, self.memo, self.active = sql, {}, set()


def _text(sql, toks):
    return sql[toks[0].start:toks[-1].end].strip() if toks else ""


def _out_names(node, depth=0):
    """Output column names of a Select / SetOp / Query (None for a name that cannot be known, e.g. an unnamed expression)."""
    if depth > MAX_DEPTH:
        return []
    if isinstance(node, Query):
        names = _out_names(node.body, depth + 1)
        cn = getattr(node, "col_names", None)
        return list(cn) + names[len(cn):] if cn else names
    if isinstance(node, SetOp):
        return _out_names(node.parts[0], depth + 1)
    names = []
    for it in node.items:
        if it.star:
            names.append(("*", it.star))
        elif it.alias:
            names.append(it.alias)
        else:
            toks = it.toks
            names.append(toks[-1].val if len(toks) >= 1 and toks[-1].kind == "id" and (len(toks) == 1 or toks[-2].val == ".") else None)
    return names


def column_lineage(sql, column):
    """Where the output column `column` of a SELECT statement comes from.

    Returns {ok, error?, expression, alias, kind, select_text, columns:[{table, column, assumed}], context:[{clause, text, columns}],
    tables:[{name, alias, join_type, on}], unresolved:[...], sql}. ok is False only when the statement cannot be parsed at all."""
    try:
        q = _cached_parse(sql)
    except SqlParseError as exc:
        return {"ok": False, "error": str(exc), "columns": [], "context": [], "tables": [], "unresolved": [f"the SQL could not be parsed: {exc}"], "sql": sql}
    ctx = _Ctx(sql)
    res = Result()
    try:
        _resolve_output(q, column, ctx, res, [], 0)
    except SqlParseError as exc:
        res.unresolved.append(str(exc))
    return {"ok": True, "expression": res.expression, "alias": res.alias or column, "kind": res.kind or "unknown", "select_text": res.select_text,
            "columns": res.columns, "context": res.context, "tables": res.tables, "unresolved": res.unresolved, "sql": sql, "flags": sorted(res.flags), "chain": res.chain}


@lru_cache(maxsize=256)
def _cached_parse(sql):
    return parse(sql)


def output_columns(sql):
    """Names the statement's SELECT list gives its output columns (None for an unnamed expression, '*' markers for stars)."""
    try:
        return [n if not isinstance(n, tuple) else "*" for n in _out_names(_cached_parse(sql))]
    except SqlParseError:
        return []


def _resolve_output(node, column, ctx, res, outer, depth):
    if depth > MAX_DEPTH:
        res.unresolved.append("the query is nested too deeply to follow")
        return
    if isinstance(node, Query):
        cn = getattr(node, "col_names", None)
        if cn:
            names = [x.lower() for x in cn]
            if column.lower() in names:
                names_body = _out_names(node.body)
                idx = names.index(column.lower())
                if idx < len(names_body) and isinstance(names_body[idx], str):
                    column = names_body[idx]
                elif idx < len(names_body):
                    column = None if names_body[idx] is None else column
        if column is None:
            return
        return _resolve_output(node.body, column, ctx, res, outer, depth + 1)
    if isinstance(node, SetOp):
        first = _out_names(node.parts[0])
        pos = next((i for i, n in enumerate(first) if isinstance(n, str) and n.lower() == column.lower()), None)
        res.flags.add("union")
        for k, part in enumerate(node.parts):
            if pos is None:
                _resolve_output(part, column, ctx, res, outer, depth + 1)
            else:
                _resolve_pos(part, pos, column, ctx, res, outer, depth + 1)
        return
    _resolve_select(node, column, ctx, res, outer, depth)


def _resolve_pos(node, pos, column, ctx, res, outer, depth):
    """The output column at position `pos` (0-based): UNION branches and unnamed subquery columns are matched by position, not by name."""
    if depth > MAX_DEPTH:
        res.unresolved.append("the query is nested too deeply to follow")
        return
    if isinstance(node, Query):
        return _resolve_pos(node.body, pos, column, ctx, res, outer, depth + 1)
    if isinstance(node, SetOp):
        res.flags.add("union")
        for part in node.parts:
            _resolve_pos(part, pos, column, ctx, res, outer, depth + 1)
        return
    if pos >= len(node.items) or any(it.star for it in node.items[:pos + 1]):
        names = _out_names(node)
        nm = names[pos] if pos < len(names) and isinstance(names[pos], str) else column
        return _resolve_select(node, nm, ctx, res, outer, depth)
    item = node.items[pos]
    key = (id(node), "#%d" % pos)
    if key in ctx.active:
        res.unresolved.append("circular reference while resolving a column")
        return
    if key in ctx.memo:
        res.merge(ctx.memo[key])
        return
    ctx.active.add(key)
    sub = Result()
    try:
        sources = _flatten_sources(node.sources)
        _tables(sources, ctx, sub)
        _resolve_item(node, item, column, sources, [sources] + outer, ctx, sub, depth)
    finally:
        ctx.active.discard(key)
    ctx.memo[key] = sub
    res.merge(sub)
    for attr in ("expression", "kind", "alias", "select_text"):
        if getattr(res, attr) is None:
            setattr(res, attr, getattr(sub, attr))


def _resolve_select(sel, column, ctx, res, outer, depth):
    key = (id(sel), column.lower())
    if key in ctx.active:
        res.unresolved.append(f"circular reference while resolving {column}")
        return
    if key in ctx.memo:
        res.merge(ctx.memo[key])
        return
    ctx.active.add(key)
    sub = Result()
    try:
        _resolve_select_uncached(sel, column, ctx, sub, outer, depth)
    finally:
        ctx.active.discard(key)
    ctx.memo[key] = sub
    res.merge(sub)
    for attr in ("expression", "kind", "alias", "select_text"):
        if getattr(res, attr) is None:
            setattr(res, attr, getattr(sub, attr))


def _find_item(sel, column):
    low = column.lower()
    for idx, it in enumerate(sel.items):
        if it.star:
            continue
        nm = it.alias or (it.toks[-1].val if it.toks and it.toks[-1].kind == "id" and (len(it.toks) == 1 or it.toks[-2].val == ".") else None)
        if nm and nm.lower() == low:
            return idx, it
    return None, None


def _source_columns(src, depth=0):
    """Column names a FROM source offers, or None when unknown (a physical table)."""
    if src.kind in ("subquery", "cte"):
        names = _out_names(src.query)
        if any(isinstance(n, tuple) for n in names):
            return None
        return [n for n in names if n]
    return None


def _resolve_select_uncached(sel, column, ctx, res, outer, depth):
    sources = _flatten_sources(sel.sources)
    _tables(sources, ctx, res)
    idx, item = _find_item(sel, column)
    scope = [sources] + outer
    if item is None:                                                # not named in the list: maybe covered by a star
        stars = [it for it in sel.items if it.star]
        if not stars:
            res.unresolved.append(f"the query has no output column named {column}")
            return
        res.expression, res.kind, res.alias = f"{'*' if stars[0].star == '*' else stars[0].star + '.*'}", "direct", column
        res.select_text = res.expression
        for st in stars:
            targets = sources if st.star == "*" else [s for s in sources if s.label == st.star or (s.name or "").lower() == st.star]
            if not targets:
                res.unresolved.append(f"{st.star}.* refers to an unknown table or alias")
                continue
            cands = []
            for s in targets:
                cols = _source_columns(s)
                if cols is None or any(c.lower() == column.lower() for c in cols):
                    cands.append(s)
            if len(cands) == 1:
                _from_source(cands[0], column, ctx, res, scope, depth, assumed=_source_columns(cands[0]) is None and len(targets) > 1 or _source_columns(cands[0]) is None)
            elif len(cands) > 1:
                res.unresolved.append(f"{column} comes from SELECT *, and several tables could supply it ({', '.join(c.name or c.alias or '?' for c in cands)}): list the columns in the query to make this exact")
                for c in cands:
                    _from_source(c, column, ctx, res, scope, depth, assumed=True)
        if not res.columns and not res.unresolved:
            res.unresolved.append(f"the query has no output column named {column}")
        _context(sel, sources, scope, ctx, res, depth)
        return
    _resolve_item(sel, item, column, sources, scope, ctx, res, depth)


def _tables(sources, ctx, res):
    for s in sources:
        if s.kind == "table":
            entry = {"name": s.name, "alias": s.alias, "join_type": s.join_type, "on": _text(ctx.sql, s.on) if s.on else None}
            if entry not in res.tables:
                res.tables.append(entry)
        elif s.kind == "other":
            res.unresolved.append(f"{s.name} is a table function: its columns cannot be traced")


def _resolve_item(sel, item, column, sources, scope, ctx, res, depth):
    sql = ctx.sql
    expr_text = _text(sql, item.toks)
    ex = analyze_expr(item.toks, sel.ctes)
    res.expression, res.alias = expr_text, item.alias or column
    res.chain.append({"alias": item.alias or column, "expression": expr_text, "kind": None})
    res.select_text = expr_text + (f" AS {item.alias}" if item.alias else "")
    if ex.has_window:
        res.kind = "window"
    elif ex.has_agg:
        res.kind = "aggregated"
    elif ex.has_case or ex.has_cond_func:
        res.kind = "conditional"
    elif not ex.refs and not ex.subs:
        res.kind = "constant"
    elif len(item.toks) <= 3 and len(ex.refs) == 1 and not ex.has_func and not ex.has_op and not ex.has_literal:
        res.kind = "direct" if (item.alias is None or item.alias.lower() == ex.refs[0][1].lower()) else "renamed"
    elif ex.has_func and not ex.has_op and len(ex.refs) == 1 and not ex.has_literal:
        res.kind = "derived"
    else:
        res.kind = "calculated"
    res.chain[0]["kind"] = res.kind
    for q, name in ex.refs:
        _resolve_ref(q, name, scope, ctx, res, depth)
    for sq in ex.subs:
        _resolve_pos(sq, 0, column, ctx, res, scope, depth + 1)
    for q in ex.stars:
        for s in sources:
            if s.label == q:
                res.unresolved.append(f"{q}.* inside an expression cannot be traced to single columns")
    _context(sel, sources, scope, ctx, res, depth)


def _flatten_sources(sources):
    out = []
    for s in sources:
        if s.kind == "group":
            out.extend(_flatten_sources(s.query))
        else:
            out.append(s)
            out.extend(_flatten_sources(getattr(s, "extra", [])))
    return out


def _context(sel, sources, scope, ctx, res, depth):
    sql = ctx.sql
    for clause, toks in (("where", sel.where), ("group_by", sel.group), ("having", sel.having)):
        _add_context(clause, toks, sel, scope, ctx, res, depth)
    for s in sources:
        if s.on:
            _add_context("join", s.on, sel, scope, ctx, res, depth)
        if s.using:
            cols = Result()
            for u in s.using:
                _resolve_ref(None, u, scope, ctx, cols, depth)
            entry = {"clause": "join", "text": f"{s.join_type or 'JOIN'} {s.name or s.alias or ''} USING ({', '.join(s.using)})", "columns": cols.columns}
            if entry not in res.context:
                res.context.append(entry)


def _add_context(clause, toks, sel, scope, ctx, res, depth):
    if not toks:
        return
    sub = Result()
    ex = analyze_expr(toks, sel.ctes)
    for q, name in ex.refs:
        _resolve_ref(q, name, scope, ctx, sub, depth)
    for sq in ex.subs:
        _resolve_pos(sq, 0, "", ctx, sub, scope, depth + 1)
    entry = {"clause": clause, "text": _text(ctx.sql, toks), "columns": sub.columns}
    if entry not in res.context:
        res.context.append(entry)
    for u in sub.unresolved:
        if u not in res.unresolved:
            res.unresolved.append(u)


def _resolve_ref(qual, name, scope, ctx, res, depth):
    """One column reference (qualifier.name) against the scopes, innermost first."""
    for level, sources in enumerate(scope):
        if qual:
            q = qual.lower()
            hit = [s for s in sources if s.label == q or (s.name or "").lower() == q or (s.name or "").lower().endswith("." + q)]
            if hit:
                _from_source(hit[0], name, ctx, res, scope[level:], depth)
                return
            continue
        cands = []
        for s in sources:
            cols = _source_columns(s)
            if cols is None:
                cands.append((s, False))
            elif any(c.lower() == name.lower() for c in cols):
                cands.append((s, True))
        known = [c for c in cands if c[1]]
        if len(known) == 1:
            _from_source(known[0][0], name, ctx, res, scope[level:], depth)
            return
        if len(known) > 1:
            res.unresolved.append(f"column {name} is ambiguous between {', '.join(c[0].label for c in known)}")
            _from_source(known[0][0], name, ctx, res, scope[level:], depth)
            return
        unknown = [c[0] for c in cands if not c[1]]
        if len(unknown) == 1:
            _from_source(unknown[0], name, ctx, res, scope[level:], depth, assumed=len(sources) > 1)
            return
        if len(unknown) > 1:
            res.unresolved.append(f"column {name} has no table qualifier and could come from {', '.join(s.name or s.alias or '?' for s in unknown)}: qualify it with a table alias")
            for s in unknown:
                _from_source(s, name, ctx, res, scope[level:], depth, assumed=True)
            return
    if not any(scope):
        res.unresolved.append(f"column {name} has no source table")
    else:
        res.unresolved.append(f"column {(qual + '.') if qual else ''}{name} could not be matched to any table in the query")


def _from_source(src, column, ctx, res, scope, depth, assumed=False):
    if src.kind == "table":
        res.add_col(src.name, column, src.alias, assumed)
        if assumed:
            res.flags.add("assumed")
    elif src.kind in ("subquery", "cte"):
        inner = Result()
        _resolve_output(src.query, column, ctx, inner, [], depth + 1)
        if not inner.columns and not inner.unresolved:
            res.unresolved.append(f"{src.label} has no column {column}")
        # the inner query's value expression and context are part of the story; its columns replace this reference
        res.merge(inner)
        res.flags.add("nested")
    else:
        res.unresolved.append(f"{src.name} cannot be traced")
