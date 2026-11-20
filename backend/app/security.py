"""Password hashing and session tokens. Standard library only (scrypt, secrets, hmac)."""
import base64, hashlib, hmac, secrets

_N, _R, _P = 2**14, 8, 1          # scrypt cost parameters (~16 MB, tens of ms)
MIN_PASSWORD_LEN = 10

def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LEN} characters")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(_N, _R, _P,
        base64.b64encode(salt).decode(), base64.b64encode(dk).decode())

def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time check. A missing hash (SSO-only user) never verifies."""
    if not stored:
        return False
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)

def new_session_token() -> tuple[str, str]:
    """Returns (token_for_client, token_hash_for_database). Only the hash is stored."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
