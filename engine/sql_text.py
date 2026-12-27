"""M46: reading SQL text for the SQL Editor: statement splitting, safety classification and password redaction.
This is a lexer, not a parser: it knows where strings, quoted names and comments are, so that a ';' or a keyword inside them is ignored."""
import re

_DOLLAR = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
_DELIMITER = re.compile(r"[ \t]*delimiter[ \t]+(\S+)[^\n]*", re.I)


def spans(sql, dialect):
    """Yield (kind, start, end) with kind in code | string | ident | comment, covering the whole text."""
    i, n, code = 0, len(sql), 0
    mysql = dialect == "mysql"
    while i < n:
        c, two, kind, end = sql[i], sql[i:i + 2], None, i
        if (two == "--" and (not mysql or i + 2 >= n or sql[i + 2] <= " ")) or (mysql and c == "#"):
            j = sql.find("\n", i)
            kind, end = "comment", n if j < 0 else j
        elif two == "/*":
            depth, j = 1, i + 2
            while j < n and depth:
                if sql[j:j + 2] == "*/":
                    depth, j = depth - 1, j + 2
                elif not mysql and sql[j:j + 2] == "/*":
                    depth, j = depth + 1, j + 2
                else:
                    j += 1
            kind, end = "comment", j
        elif c in "'\"`":
            escapes = (mysql and c != "`") or (c == "'" and i > 0 and sql[i - 1] in "eE" and (i < 2 or not sql[i - 2].isalnum()))
            j = i + 1
            while j < n:
                if escapes and sql[j] == "\\":
                    j += 2
                elif sql[j] == c:
                    if sql[j + 1:j + 2] == c:
                        j += 2
                    else:
                        j += 1
                        break
                else:
                    j += 1
            kind, end = ("string" if c == "'" or (mysql and c == '"') else "ident"), min(j, n)
        elif c == "$" and not mysql and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_")):
            m = _DOLLAR.match(sql, i)
            if m:
                j = sql.find(m.group(0), m.end())
                kind, end = "string", n if j < 0 else j + len(m.group(0))
        if kind:
            if i > code:
                yield "code", code, i
            yield kind, i, end
            i = code = end
        else:
            i += 1
    if n > code:
        yield "code", code, n


def mask(sql, dialect):
    """The same text with strings, quoted names and comments blanked (positions unchanged)."""
    out = list(sql)
    for kind, a, b in spans(sql, dialect):
        if kind != "code":
            for k in range(a, b):
                if out[k] != "\n":
                    out[k] = " " if kind == "comment" else "_"
    return "".join(out)


def split_statements(sql, dialect="postgres"):
    """[{sql, start, end}]. Comment-only pieces are dropped. MySQL honours the client DELIMITER command.
    PostgreSQL: a routine written with BEGIN ATOMIC ... END is kept whole."""
    masked = mask(sql, dialect)
    out, delim, start, i, n = [], ";", 0, 0, len(sql)

    def emit(a, b):
        raw, m = sql[a:b], masked[a:b]
        if m.strip():
            lead = len(m) - len(m.lstrip())
            out.append({"sql": raw[lead:].rstrip(), "start": a + lead, "end": b})

    while i < n:
        if dialect == "mysql" and (i == 0 or sql[i - 1] == "\n") and not masked[start:i].strip():
            d = _DELIMITER.match(masked, i)
            if d:
                delim = sql[d.start(1):d.end(1)]
                i = start = d.end()
                continue
        if masked.startswith(delim, i):
            head = masked[start:i]
            if dialect == "postgres" and re.search(r"\bbegin\s+atomic\b", head, re.I) and not re.search(r"\bend\s*$", head, re.I):
                i += 1
                continue
            emit(start, i)
            i += len(delim)
            start = i
        else:
            i += 1
    emit(start, n)
    return out


def statement_at(statements, position):
    """The statement the cursor is in: the last one starting at or before it (the first when the cursor is above all of them)."""
    best = None
    for s in statements:
        if s["start"] <= position:
            best = s
    return best or (statements[0] if statements else None)


def keyword(statement, dialect="postgres"):
    m = re.search(r"[A-Za-z]+", mask(statement, dialect))
    return m.group(0).upper() if m else ""


def _words(statement, dialect):
    return re.findall(r"[A-Za-z_]+", mask(statement, dialect).upper())


def returns_rows_only(statement, dialect):
    """True for a plain query that can safely be read row by row (no data change can be hidden inside it)."""
    words = _words(statement, dialect)
    return bool(words) and words[0] in ("SELECT", "WITH", "VALUES", "TABLE") and not {"INSERT", "UPDATE", "DELETE", "MERGE", "INTO"} & set(words)


def danger(statement, dialect="postgres"):
    """Why this statement needs confirmation, or None."""
    words = _words(statement, dialect)
    if not words:
        return None
    first, rest = words[0], set(words)
    if first in ("DROP", "TRUNCATE"):
        return f"{first} removes data or objects permanently"
    if first == "ALTER" and "DROP" in rest:
        return "ALTER ... DROP removes part of an object"
    if first in ("DELETE", "UPDATE") and "WHERE" not in rest:
        return f"{first} without WHERE changes every row"
    if first == "WITH" and {"DELETE", "UPDATE"} & rest and "WHERE" not in rest:
        return "a data change without WHERE changes every row"
    if first in ("REVOKE", "REPLACE"):
        return f"{first} can remove access or overwrite rows"
    return None


_READ_WORDS = {"SELECT", "WITH", "VALUES", "TABLE", "SHOW", "EXPLAIN", "DESCRIBE", "DESC"}
_WRITE_WORDS = {"INSERT", "UPDATE", "DELETE", "MERGE", "INTO", "CREATE", "DROP", "ALTER", "TRUNCATE", "GRANT", "REVOKE"}


def allowed_read_only(statement, dialect="postgres"):
    words = _words(statement, dialect)
    if not words or words[0] not in _READ_WORDS:
        return False
    if words[0] == "SHOW":
        return True
    return not (_WRITE_WORDS & set(words))


_SECRET = re.compile(r"(?is)\b((?:encrypted\s+)?password(?:\s*\(|\s*=)?|identified\s+(?:with\s+\S+\s+)?(?:by|as)(?:\s+password)?)(\s*)"
                     r"('(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.|\"\")*\"|\$([A-Za-z_]*)\$.*?\$\4\$)")


def redact(sql):
    """Passwords written in SQL (CREATE ROLE ... PASSWORD 'x', IDENTIFIED BY 'x') never reach history or saved scripts."""
    return _SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}'********'", sql)
