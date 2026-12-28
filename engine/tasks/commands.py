"""Command lines are split into argument lists here and started without any shell, so ; | > ` $( ) have no meaning.
Writing one unquoted is reported instead of being silently passed on as text."""
import shlex

MAX_LINES = 50
_OPERATORS = ";|&<>`"


def parse_lines(text):
    """[[token, ...], ...], one list per command line. Blank lines and lines starting with # are skipped."""
    out = []
    for number, line in enumerate(str(text or "").split("\n"), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        quote, escaped = None, False
        for i, ch in enumerate(line):
            if escaped:
                escaped = False
            elif ch == "\\" and quote != "'":
                escaped = True
            elif quote:
                quote = None if ch == quote else quote
            elif ch in "\"'":
                quote = ch
            elif ch in _OPERATORS or line.startswith("$(", i):
                raise ValueError(f"line {number}: {ch!r} is a shell operator and no shell is used. Put it in quotes to pass it as text, "
                                 "or use a script.")
        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            raise ValueError(f"line {number}: {exc}")
        if tokens:
            out.append(tokens)
    if len(out) > MAX_LINES:
        raise ValueError(f"at most {MAX_LINES} command lines are allowed")
    return out
