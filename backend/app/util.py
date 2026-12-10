"""Small pure helpers (no web or database imports, so they are unit-testable anywhere)."""
import re

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not _EMAIL.match(e) or len(e) > 254:
        raise ValueError("invalid email address")
    return e


def slugify(name: str) -> str:
    """Organisation slug: matches the database rule ^[a-z0-9][a-z0-9-]{1,62}$."""
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:50].strip("-")
    if not s:
        s = "org"
    if len(s) < 2:
        s += "-org"
    return s


MAX_SPEC_BYTES = 512 * 1024


def check_spec_structure(spec) -> str | None:
    """Minimal structural check done on every save. Returns an error message or None.
    Full validation (fields, expressions, connections) is the engine's job (validate/publish)."""
    import json
    if not isinstance(spec, dict):
        return "spec must be a JSON object"
    if not isinstance(spec.get("nodes"), list) or not isinstance(spec.get("edges"), list):
        return "spec needs 'nodes' and 'edges' lists"
    if len(json.dumps(spec, default=str)) > MAX_SPEC_BYTES:
        return f"spec is larger than {MAX_SPEC_BYTES // 1024} KB"
    from engine.ops_webservice import credential_problems       # M33: a credential in plain text is never stored, not even in a draft
    return credential_problems(spec)
