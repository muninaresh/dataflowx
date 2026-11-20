"""Authentication, tenant context, permission checks and audit helper shared by all routes."""
import contextlib
import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException
from psycopg.types.json import Jsonb

from .db import connection, set_org
from .security import hash_token


@dataclass
class Ctx:
    user_id: uuid.UUID
    email: str
    org_id: uuid.UUID
    role_id: str
    permissions: frozenset


def current_session(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    th = hash_token(authorization[7:].strip())
    with connection() as conn:
        row = conn.execute(
            "SELECT s.user_id, u.email, u.display_name FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND u.is_active",
            (th,),
        ).fetchone()
    if not row:
        raise HTTPException(401, "invalid or expired session", headers={"WWW-Authenticate": "Bearer"})
    return {**row, "token_hash": th}


def current_ctx(sess: dict = Depends(current_session), x_org_id: str | None = Header(default=None)) -> Ctx:
    """Which organisation is this request for? Must be one the user belongs to."""
    if not x_org_id:
        raise HTTPException(400, "X-Org-Id header is required")
    try:
        org = uuid.UUID(x_org_id)
    except ValueError:
        raise HTTPException(400, "X-Org-Id is not a valid id")
    with connection() as conn:
        m = conn.execute(
            "SELECT role_id FROM my_memberships(%s) WHERE organization_id = %s", (sess["user_id"], org)
        ).fetchone()
        if not m:
            raise HTTPException(403, "you are not a member of this organisation")
        perms = {r["permission"] for r in conn.execute(
            "SELECT permission FROM role_permissions WHERE role_id = %s", (m["role_id"],))}
    return Ctx(sess["user_id"], sess["email"], org, m["role_id"], frozenset(perms))


def require(ctx: Ctx, permission: str) -> None:
    if permission not in ctx.permissions:
        raise HTTPException(403, f"your role ({ctx.role_id}) lacks permission {permission}")


@contextlib.contextmanager
def tenant_tx(ctx: Ctx):
    """A transaction with the tenant context set, so row-level security filters every query."""
    with connection() as conn:
        set_org(conn, ctx.org_id)
        yield conn


def audit(conn, org_id, actor_id, action: str, object_type: str, object_id=None, detail: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_events (organization_id, actor_user_id, action, object_type, object_id, detail) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (org_id, actor_id, action, object_type, object_id, Jsonb(detail or {})),
    )
