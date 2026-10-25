"""Password hashing: Argon2id (argon2-cffi, RFC 9106 parameters), the OWASP-recommended algorithm.

Hashes made before Argon2id (werkzeug ``scrypt:`` or ``pbkdf2:sha256:`` strings) still verify, and ``verify`` reports
that they need rehashing so sign-in can upgrade them in place. Nothing here invents cryptography: the library chooses the
salt, encodes the parameters in the hash and compares in constant time.
"""
from __future__ import annotations

from typing import Tuple

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from werkzeug.security import check_password_hash

_HASHER = PasswordHasher()  # Argon2id, 64 MiB memory, 3 passes, 4 lanes (argon2-cffi defaults = RFC 9106 low-memory profile)
_LEGACY = ('scrypt:', 'pbkdf2:')


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify(stored: str, password: str) -> Tuple[bool, bool]:
    """(matches, needs_rehash). Legacy werkzeug hashes always need rehashing once they match."""
    if stored.startswith(_LEGACY):
        ok = check_password_hash(stored, password)
        return ok, ok
    try:
        _HASHER.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False
    return True, _HASHER.check_needs_rehash(stored)
