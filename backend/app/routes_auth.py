"""Registration, login, logout, current user."""
import os
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from .db import connection, set_org
from .deps import Ctx, audit, current_ctx, current_session
from .security import hash_password, new_session_token, verify_password
from .util import normalize_email, slugify

router = APIRouter(prefix="/api/v1")

SESSION_HOURS = int(os.environ.get("DATAFLOWX_SESSION_HOURS", "8"))
# Verified when the email is unknown, so unknown and wrong-password logins take similar time.
_DUMMY_HASH = hash_password("not-a-real-password")


class RegisterIn(BaseModel):
    org_name: str = Field(min_length=2, max_length=100)
    email: str
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=10, max_length=200)
    workspace_name: str = Field(default="Default", min_length=1, max_length=100)


class LoginIn(BaseModel):
    email: str
    password: str = Field(max_length=200)


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn):
    """Creates an organisation, its first admin user and a first workspace.
    Disabled unless DATAFLOWX_ALLOW_REGISTRATION=true (development convenience)."""
    if os.environ.get("DATAFLOWX_ALLOW_REGISTRATION", "false").lower() != "true":
        raise HTTPException(403, "self-registration is disabled")
    try:
        email = normalize_email(body.email)
        pw_hash = hash_password(body.password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    with connection() as conn:
        set_org(conn, org_id)  # the new organisation's context, so row-level security allows the inserts
        try:
            with conn.transaction():
                conn.execute("INSERT INTO users (id, email, display_name, password_hash) VALUES (%s,%s,%s,%s)",
                             (user_id, email, body.display_name.strip(), pw_hash))
        except UniqueViolation:
            raise HTTPException(409, "email already registered")
        slug = slugify(body.org_name)
        for _ in range(2):
            try:
                with conn.transaction():
                    conn.execute("INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s)",
                                 (org_id, body.org_name.strip(), slug))
                break
            except UniqueViolation:
                slug = f"{slug[:50]}-{secrets.token_hex(2)}"
        else:
            raise HTTPException(409, "could not allocate a unique organisation slug")
        conn.execute("INSERT INTO memberships (organization_id, user_id, role_id) VALUES (%s,%s,'org_admin')",
                     (org_id, user_id))
        ws_id = uuid.uuid4()
        conn.execute("INSERT INTO workspaces (id, organization_id, name) VALUES (%s,%s,%s)",
                     (ws_id, org_id, body.workspace_name.strip()))
        audit(conn, org_id, user_id, "organization.register", "organization", org_id, {"slug": slug})
    return {"organization_id": org_id, "user_id": user_id, "workspace_id": ws_id, "slug": slug}


@router.post("/auth/login")
def login(body: LoginIn):
    try:
        email = normalize_email(body.email)
    except ValueError:
        email = None
    with connection() as conn:
        user = conn.execute("SELECT id, password_hash, is_active FROM users WHERE email = %s", (email,)).fetchone() if email else None
        ok = verify_password(body.password, user["password_hash"] if user else _DUMMY_HASH)
        if not (user and ok and user["is_active"]):
            raise HTTPException(401, "invalid email or password")
        token, token_hash = new_session_token()
        conn.execute(
            "INSERT INTO sessions (user_id, token_hash, expires_at) VALUES (%s, %s, now() + make_interval(hours => %s))",
            (user["id"], token_hash, SESSION_HOURS))
        orgs = conn.execute("SELECT organization_id, organization_name, role_id FROM my_memberships(%s)",
                            (user["id"],)).fetchall()
    return {"access_token": token, "token_type": "bearer", "expires_in_hours": SESSION_HOURS, "organizations": orgs}


@router.post("/auth/logout", status_code=204)
def logout(sess: dict = Depends(current_session)):
    with connection() as conn:
        conn.execute("UPDATE sessions SET revoked_at = now() WHERE token_hash = %s", (sess["token_hash"],))


@router.get("/my-permissions")
def my_permissions(ctx: Ctx = Depends(current_ctx)):
    """What the signed-in user may do in the chosen organisation. The browser uses it to show only the actions that will be accepted;
    the server still checks every request itself."""
    return {"role": ctx.role_id, "permissions": sorted(ctx.permissions)}


@router.get("/me")
def me(sess: dict = Depends(current_session)):
    with connection() as conn:
        orgs = conn.execute("SELECT organization_id, organization_name, role_id FROM my_memberships(%s)",
                            (sess["user_id"],)).fetchall()
    return {"user_id": sess["user_id"], "email": sess["email"], "display_name": sess["display_name"], "organizations": orgs}
