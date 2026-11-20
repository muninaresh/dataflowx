"""Secret references. Connections store a REFERENCE, never a password.

Only environment variables whose names start with DFX_SECRET_ can be referenced, so a
connection can never be pointed at DATABASE_URL or any other platform variable.
Later versions add customer-side vaults and an encrypted platform store behind the same idea.
"""
import os
import re

_REF = re.compile(r"^env:(DFX_SECRET_[A-Z0-9_]{1,64})$")


def resolve_secret(ref):
    m = _REF.match(ref or "")
    if not m:
        raise ValueError("secret reference must look like env:DFX_SECRET_NAME")
    value = os.environ.get(m.group(1))
    if value is None:
        raise ValueError(f"secret {m.group(1)} is not set in the runtime environment")
    return value
