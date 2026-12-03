"""Column delimiters for flat files (CSV, pipe, tab ... separated).

One place says which delimiters exist and what a valid one is, so the file connector, the CSV source and the CSV target
(and the browser, which mirrors PRESETS) always agree.

A delimiter is stored as the CHARACTER itself ("|", "\t"), never as a name. For people who write a mapping by hand the
names ("tab", "pipe", "semicolon" ...) and the two-character text "\\t" are also understood and turned into the character.
Python's csv module works with exactly one character, so a custom delimiter is one character as well.
"""

# (key, label, character): the order of the dropdown. "custom" is added by the browser.
PRESETS = (
    ("comma", "Comma ( , )", ","),
    ("pipe", "Pipe ( | )", "|"),
    ("tab", "Tab", "\t"),
    ("semicolon", "Semicolon ( ; )", ";"),
    ("colon", "Colon ( : )", ":"),
    ("caret", "Caret ( ^ )", "^"),
    ("tilde", "Tilde ( ~ )", "~"),
)
DEFAULT = ","
_BY_NAME = {key: ch for key, _label, ch in PRESETS}
_ALIASES = {"\\t": "\t", "tsv": "\t", "csv": ",", "space": " "}

# What a custom delimiter may NOT be: it would make the file impossible to read back.
_FORBIDDEN = {'"': "the double quote is the quoting character", "\n": "a line break ends a row", "\r": "a line break ends a row",
              "\x00": "a NUL character is not allowed"}


def normalize(value):
    """The delimiter character for `value` (None or "" means the default comma). A name such as "pipe" or "TAB" and the text
    backslash-t are accepted. Returns the value unchanged when it is already one character. Raises ValueError with a message
    for the user when the result is not a usable delimiter."""
    if value is None or value == "":
        return DEFAULT
    if not isinstance(value, str):
        raise ValueError("the delimiter must be text")
    if len(value) > 1:
        key = value.strip().lower()
        if key in _BY_NAME:
            value = _BY_NAME[key]
        elif key in _ALIASES or value in _ALIASES:
            value = _ALIASES.get(value, _ALIASES.get(key))
        else:
            raise ValueError(f"the delimiter must be a single character (got {value!r}); "
                             "use one of comma, pipe, tab, semicolon, colon, caret, tilde or a single custom character")
    if value in _FORBIDDEN:
        raise ValueError(f"{value!r} cannot be a delimiter: {_FORBIDDEN[value]}")
    if value.isalnum():
        raise ValueError(f"{value!r} cannot be a delimiter: letters and digits occur inside the data")
    return value


def problem(value):
    """A message for the user when `value` is not a usable delimiter, else None."""
    try:
        normalize(value)
    except ValueError as exc:
        return str(exc)
    return None


def name_of(value):
    """The preset key for a delimiter character ("|" -> "pipe"), or "custom"."""
    ch = normalize(value)
    return next((key for key, _label, c in PRESETS if c == ch), "custom")
