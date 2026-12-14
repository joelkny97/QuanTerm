"""Encryption for secrets kept in the database (notebook runtime tokens, data-source API keys): Fernet with a key from
``QUANTERM_SECRET_KEY`` or a local key file.

The key file (``artifacts/.secret-key``, mode 600) is created on first use when no environment key is set.
Secrets are decrypted only to call the provider or runtime; the API never returns them.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
from typing import Optional

KEY_FILE = Path(__file__).resolve().parents[2] / 'artifacts' / '.secret-key'


def _key() -> bytes:
    configured = os.environ.get('QUANTERM_SECRET_KEY')
    if configured:
        return base64.urlsafe_b64encode(hashlib.sha256(configured.encode()).digest())
    path = Path(os.environ.get('QUANTERM_SECRET_KEY_FILE') or KEY_FILE)
    if not path.exists():
        from cryptography.fernet import Fernet
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(Fernet.generate_key())
    return path.read_bytes().strip()


def seal(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    from cryptography.fernet import Fernet
    return Fernet(_key()).encrypt(value.encode()).decode()


def unseal(value: Optional[str]) -> str:
    if not value:
        return ''
    from cryptography.fernet import Fernet, InvalidToken
    try:
        return Fernet(_key()).decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValueError('this runtime token was saved with another secret key; enter it again') from exc


def hint(value: str) -> str:
    """'…a1b2' so people can tell tokens apart without seeing them."""
    return f'…{value[-4:]}' if len(value) >= 8 else 'set'
