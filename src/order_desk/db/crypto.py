"""Encryption at rest for the secrets an org keeps in its settings."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    """Fernet under a key derived from a secret string.

    Deriving through SHA-256 lets any sufficiently random string be the key
    material -- a dedicated SETTINGS_ENCRYPTION_KEY, or the JWT secret when
    none is set -- instead of demanding Fernet's own key format. An empty
    value stays empty so an unset setting is still recognisably unset.
    """

    def __init__(self, key_material: str) -> None:
        if not key_material:
            raise ValueError("key material is required to encrypt settings")
        digest = hashlib.sha256(key_material.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode() if plain else ""

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode() if token else ""

    def decrypt_or_unset(self, token: str) -> str:
        """A secret sealed under another key reads as unset. After a key
        change the org can then open its settings and enter it again, where
        an error here would lock it out of the very page that fixes it."""
        try:
            return self.decrypt(token)
        except InvalidToken:
            return ""
