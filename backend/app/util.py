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
