"""What the API may say about a connection. A whitelist: a column added to the table later is NOT exposed by accident.
Never contains the password, its ciphertext or the resolved secret."""
from .connection_types import CONNECTION_TYPES

PUBLIC_FIELDS = ("id", "workspace_id", "name", "type", "config", "secret_ref", "created_at")


def public_row(row):
    out = {k: row[k] for k in PUBLIC_FIELDS if k in row.keys()} if hasattr(row, "keys") else {k: row[k] for k in PUBLIC_FIELDS}
    info = CONNECTION_TYPES.get(out.get("type"), {})
    out["category"] = info.get("category")
    # Only whether a stored password exists: the UI shows "password set" and never receives the value.
    out["has_password"] = bool(row["has_password"]) if "has_password" in row.keys() else bool(row.get("secret_enc"))
    return out
