"""Secrets kept in the database (the email password, a Microsoft 365 client secret) are
sealed with the server's key, so a copy of the database alone doesn't give them away.

The key is ``CODZO_SECRET_KEY``: any long random text, set once per server, e.g.

    python -c "import secrets; print(secrets.token_urlsafe(32))"

To change it, put the new key first and keep the old one after a comma
(``CODZO_SECRET_KEY=new-key,old-key``) until the settings have been saved once with the
new key; every save seals again with the first key.

Without a key, secrets are stored as they are (prefix ``plain:``) and the settings page
says so. Sealed values are Fernet tokens (AES with an HMAC-SHA256 check), so a value
changed in the database is refused rather than misread.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SEALED = "fernet:"
PLAIN = "plain:"


class SecretUnreadable(Exception):
    """A sealed secret this server can't open: its key changed or is missing."""


def _keys() -> tuple[str, ...]:
    return tuple(key.strip() for key in (os.getenv("CODZO_SECRET_KEY") or "").split(",") if key.strip())


@lru_cache(maxsize=8)
def _box(keys: tuple[str, ...]) -> MultiFernet:
    def fernet(key: str) -> Fernet:
        # Any text works as a key: HKDF turns it into the 32 bytes Fernet needs.
        derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"codzo stored secrets v1").derive(key.encode())
        return Fernet(base64.urlsafe_b64encode(derived))

    return MultiFernet([fernet(key) for key in keys])


def can_seal() -> bool:
    """Whether this server has a key, so new secrets are stored encrypted."""
    return bool(_keys())


def seal(value: str) -> str:
    """The stored form of ``value`` ("" stays "")."""
    if not value:
        return ""
    keys = _keys()
    if not keys:
        return PLAIN + value
    return SEALED + _box(keys).encrypt(value.encode()).decode()


def unseal(stored: str) -> str:
    """The secret back from its stored form; raises :class:`SecretUnreadable`."""
    if not stored:
        return ""
    if stored.startswith(PLAIN):
        return stored[len(PLAIN):]
    keys = _keys()
    if stored.startswith(SEALED) and keys:
        try:
            return _box(keys).decrypt(stored[len(SEALED):].encode()).decode()
        except InvalidToken:
            pass
    raise SecretUnreadable


def is_sealed(stored: str) -> bool:
    return stored.startswith(SEALED)


def seal_bytes(data: bytes) -> bytes:
    """The stored form of a file (an onboarding document), sealed like the secrets above."""
    keys = _keys()
    return PLAIN.encode() + data if not keys else SEALED.encode() + _box(keys).encrypt(data)


def unseal_bytes(stored: bytes) -> bytes:
    """The file back from its stored form; raises :class:`SecretUnreadable`."""
    if stored.startswith(PLAIN.encode()):
        return stored[len(PLAIN):]
    keys = _keys()
    if stored.startswith(SEALED.encode()) and keys:
        try:
            return _box(keys).decrypt(stored[len(SEALED):])
        except InvalidToken:
            pass
    raise SecretUnreadable


def keyed_hash(value: str) -> str:
    """A hash only this server can make, for short values (a 6-digit code) that a plain hash
    would give away to anyone holding the database."""
    key = hashlib.sha256(b"codzo keyed hash v1:" + "".join(_keys()[:1]).encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()
