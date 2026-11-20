"""Database access. The app connects as the NON-superuser role dfx_app so that
row-level security (tenant isolation) is always enforced."""
import contextlib
import os
import uuid

import psycopg
from psycopg.rows import dict_row


def _dsn() -> str:
    return os.environ["DATABASE_URL"]


@contextlib.contextmanager
def connection():
    """One transaction per use: commits on normal exit, rolls back on any exception."""
    with psycopg.connect(_dsn(), row_factory=dict_row) as conn:
        yield conn


def set_org(conn, org_id) -> None:
    """Equivalent of SET LOCAL app.organization_id, but parameterised. Lasts for this transaction."""
    conn.execute("SELECT set_config('app.organization_id', %s, true)", (str(org_id),))
