"""Encrypted storage of connection passwords.

A password typed in the UI is encrypted here (Fernet: AES-128-CBC + HMAC) with a key that lives ONLY in the server's
environment (DATAFLOWX_SECRET_KEY), never in the database. The database holds the ciphertext; nothing returns it to a client.
Several comma-separated keys are accepted: the first encrypts, all of them decrypt, so a key can be rotated.
Generate a key:  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Errors never contain the password or the key.
"""
import os

KEY_ENV = "DATAFLOWX_SECRET_KEY"
PREFIX = "fx1:"


class SecretStoreError(ValueError):
    """The password cannot be stored or read (no key configured, wrong key). The message is safe to show."""


def _fernet(env=None):
    from cryptography.fernet import Fernet, MultiFernet
    raw = (env if env is not None else os.environ.get(KEY_ENV, "")).strip()
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise SecretStoreError(f"Passwords cannot be stored: {KEY_ENV} is not set on the server. "
                               "Set it, or use a password reference (env:DFX_SECRET_NAME) instead.")
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except Exception:
        raise SecretStoreError(f"{KEY_ENV} is not a valid key (it must be a Fernet key).") from None


def is_configured(env=None):
    try:
        _fernet(env)
        return True
    except SecretStoreError:
        return False


def encrypt(password, env=None):
    if not isinstance(password, str) or password == "":
        raise SecretStoreError("The password is empty.")
    if len(password) > 512:
        raise SecretStoreError("The password is too long (512 characters at most).")
    return PREFIX + _fernet(env).encrypt(password.encode("utf-8")).decode("ascii")


def decrypt(token, env=None):
    if not isinstance(token, str) or not token.startswith(PREFIX):
        raise SecretStoreError("The stored password is not in a known format.")
    from cryptography.fernet import InvalidToken
    try:
        return _fernet(env).decrypt(token[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise SecretStoreError("The stored password cannot be decrypted with the current key; enter the password again.") from None
