"""Connection types: one registry that says what kinds of connection exist and how each behaves.

A connection has a CATEGORY (what the user picks first: Database or Files) and a TYPE (postgres, mysql, file).
Everything that depends on the type (the name prefix, the Source and Target operators it feeds, whether it
carries a password) is looked up here, so a new connection type is one new entry plus its connector module.

Pure module: no web framework and no database driver, so the rules can be unit-tested anywhere.
"""
import re

# category -> automatic name prefix. The prefix is applied by the server and the browser alike; the user types the rest.
CATEGORIES = {
    "database": {"label": "Database", "prefix": "db_"},
    "file": {"label": "Files", "prefix": "ff_"},
}

# type -> behaviour. source_op / target_op are the concrete operators a generic Source / Target node becomes (engine/endpoints.py).
CONNECTION_TYPES = {
    "postgres": {"label": "PostgreSQL", "category": "database", "source_op": "pg_source", "target_op": "pg_target", "has_password": True},
    "mysql": {"label": "MySQL", "category": "database", "source_op": "mysql_source", "target_op": "mysql_target", "has_password": True},
    "file": {"label": "Flat file (CSV)", "category": "file", "source_op": "csv_source", "target_op": "csv_target", "has_password": False},
}

NAME_BODY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,60}$")      # what the user types after the prefix
FULL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")                  # the stored name (legacy names such as demo_pg stay valid)
MAX_NAME = 64


def category_of(conn_type):
    info = CONNECTION_TYPES.get(conn_type)
    if not info:
        raise ValueError(f"unknown connection type {conn_type!r}")
    return info["category"]


def prefix_for(conn_type):
    return CATEGORIES[category_of(conn_type)]["prefix"]


def has_password(conn_type):
    return bool(CONNECTION_TYPES.get(conn_type, {}).get("has_password"))


def apply_prefix(conn_type, typed):
    """The full connection name for what the user typed after the prefix.

    The prefix is added exactly once: typing it again ("db_db_Prod", "DB_Prod") does not duplicate it,
    whatever the case of the typed prefix. Raises ValueError with a message for the user when the rest is empty or invalid."""
    prefix = prefix_for(conn_type)
    rest = str(typed or "").strip()
    while rest.lower().startswith(prefix.lower()):       # strip any number of typed copies, case-insensitively
        rest = rest[len(prefix):]
    if not rest:
        raise ValueError(f"Enter a name after the {prefix} prefix.")
    if not NAME_BODY.match(rest):
        raise ValueError("The name may only contain letters, digits, . _ - and must start with a letter or digit (at most "
                         f"{MAX_NAME - len(prefix)} characters after the prefix).")
    if len(prefix) + len(rest) > MAX_NAME:
        raise ValueError(f"The name is too long ({MAX_NAME} characters at most, including {prefix}).")
    return prefix + rest


def strip_prefix(conn_type, name):
    """The part of an existing name after its prefix (the whole name when it does not carry one: legacy connections)."""
    prefix = prefix_for(conn_type)
    n = str(name or "")
    return n[len(prefix):] if n.startswith(prefix) else n


def check_new_name(conn_type, name):
    """Server-side rule for a NEW connection: the name must already carry the type's prefix exactly once at the start
    and be a valid name. (The browser applies the prefix for the user; this refuses anything that bypassed it.)"""
    prefix = prefix_for(conn_type)
    n = str(name or "")
    if not n.startswith(prefix):
        raise ValueError(f"A {CONNECTION_TYPES[conn_type]['label']} connection name must start with {prefix}")
    if apply_prefix(conn_type, n[len(prefix):]) != n or n[len(prefix):].lower().startswith(prefix.lower()):
        raise ValueError(f"The prefix {prefix} must appear only once at the start of the name.")
    return n
