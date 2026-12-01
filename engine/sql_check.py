"""Static checks for a user-written SQL override (the Lookup override).

Nothing here talks to a database: it only looks at the text. The database itself is the final judge
(the query is also described with LIMIT 0 inside a read-only transaction), but these checks catch the
common mistakes early and give a plain message for each:

  * empty text
  * more than one statement (a semicolon followed by more SQL)
  * anything that does not start with SELECT / WITH / VALUES / TABLE (INSERT, UPDATE, DROP ... are refused)
  * unbalanced quotes, comments or brackets

Text inside quotes, dollar quotes and comments is skipped, so a semicolon inside a string is fine.
"""
import re

ALLOWED_START = ("SELECT", "WITH", "VALUES", "TABLE")
_FIRST_WORD = re.compile(r"[A-Za-z]+")


def _scan(sql, dialect="postgres"):
    """Yields (index, char) for every character that is real SQL code (not quoted, not a comment).
    Raises ValueError for an unterminated quote or comment."""
    mysql = dialect == "mysql"                       # MySQL: # comments, backtick names, backslash escapes, no dollar quotes
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if (c == "-" and sql.startswith("--", i)) or (mysql and c == "#"):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == "/" and sql.startswith("/*", i):
            depth, i = 1, i + 2                       # PostgreSQL block comments nest
            while i < n and depth:
                if sql.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif sql.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            if depth:
                raise ValueError("a /* comment is never closed")
            continue
        if c in ("'", '"') or (mysql and c == "`"):
            j = i + 1
            while True:
                if j >= n:
                    raise ValueError("a quote ({}) is never closed".format(c))
                if mysql and sql[j] == "\\" and c != "`":      # a backslash escapes the next character in a MySQL string
                    j += 2
                    continue
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:  # doubled quote = an escaped quote
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            continue
        if c == "$" and not mysql:
            m = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if m:
                end = sql.find(m.group(0), i + len(m.group(0)))
                if end < 0:
                    raise ValueError("a dollar-quoted string ({}) is never closed".format(m.group(0)))
                i = end + len(m.group(0))
                continue
        yield i, c
        i += 1


def check_select(sql, dialect="postgres"):
    """Returns the statement without trailing semicolons, or raises ValueError with a message meant for the user."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("the SQL is empty: write a SELECT statement")
    text = sql.strip()
    depth, end, first_word = 0, None, None
    for i, c in _scan(text, dialect):
        if c.isspace():
            continue
        if first_word is None:
            m = _FIRST_WORD.match(text, i)
            first_word = m.group(0).upper() if m else c
            if first_word not in ALLOWED_START:
                raise ValueError("only a SELECT statement is allowed (it may start with WITH): this starts with {!r}".format(first_word if m else c))
        if c == ";":
            rest = [ch for j, ch in _scan(text, dialect) if j > i and not ch.isspace() and ch != ";"]
            if rest:
                raise ValueError("only one statement is allowed: remove everything after the first semicolon")
            end = i
            break
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("there is a closing bracket ')' without an opening one")
    if first_word is None:
        raise ValueError("the SQL has only comments: write a SELECT statement")
    if depth > 0:
        raise ValueError("a bracket '(' is never closed")
    return (text if end is None else text[:end]).rstrip()
