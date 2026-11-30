"""Centralised JSON error handling.

Every problem the framework finds is a JsonError with a stable `code`, a short message, and the context where it is known:
the field path (`path`), the position in the text (`position`) and a record identifier (`record`).

Messages never contain data values: only paths, positions, lengths and the NAMES of kinds ("text", "array" ...). A rejected
row already travels with the run's reject file; the message must not copy business data into logs or the run results.

The framework does not have its own reject mechanism. `to_reject(row, error)` gives the (row, code, message) triple the
engine's runner already understands, so JSON problems follow the mapping's error policy, error limit and reject file.
"""


class JsonError(Exception):
    code = "JSON_ERROR"

    def __init__(self, message, *, path=None, position=None, record=None):
        self.message, self.path, self.position, self.record = message, path, position, record
        super().__init__(str(self))

    def __str__(self):
        text = self.message
        if self.path:
            text += f" (at {self.path})"
        if self.record is not None:
            text += f" [record {self.record}]"
        return text

    def with_context(self, *, path=None, record=None):
        """Fill in context that was not known where the error was raised. Existing context is kept."""
        if self.path is None and path is not None:
            self.path = path
        if self.record is None and record is not None:
            self.record = record
        self.args = (str(self),)
        return self


class JsonParseError(JsonError):
    """The text is not valid JSON (or is not usable text at all)."""
    code = "JSON_MALFORMED"


class JsonPathError(JsonError):
    """A JSON path expression is not valid or uses something that is not supported."""
    code = "JSON_PATH_INVALID"


class JsonStructureError(JsonError):
    """The JSON is valid but does not have the shape that was asked for (a field read inside a number, an array read as an object ...)."""
    code = "JSON_STRUCTURE"


class JsonTypeError(JsonError):
    """A value cannot be used as the requested datatype."""
    code = "JSON_TYPE"


class JsonLimitError(JsonError):
    """A configured limit (size, depth, rows) was exceeded."""
    code = "JSON_LIMIT"


class SchemaConflictError(JsonError):
    """Values of one field have kinds that cannot be promoted to one type, and the policy is to refuse."""
    code = "JSON_SCHEMA_CONFLICT"


def to_reject(row, error):
    """The engine's rejected-row triple: (row, code, message)."""
    return (row, error.code, str(error))
