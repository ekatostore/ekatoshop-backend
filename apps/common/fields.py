"""
Transparent field-level encryption at rest (Fernet / AES-128-CBC + HMAC).

Encryption is authenticated and NON-deterministic, so encrypted columns cannot
be filtered/uniqued on - only apply to fields we never query by. Key rotation is
supported via MultiFernet: the first key encrypts; any key can decrypt. Legacy
plaintext rows (written before encryption) are read through unchanged.
"""
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import models

# A valid dev-only key so local/dev works out of the box; prod supplies real
# keys via FIELD_ENCRYPTION_KEYS and refuses to boot on this default (see prod.py).
DEV_INSECURE_KEY = "xTfeUADxotwG2YBf_kgV8j46AevNtkufu4gjLfvegrY="


@lru_cache(maxsize=1)
def _cipher():
    keys = getattr(settings, "FIELD_ENCRYPTION_KEYS", [DEV_INSECURE_KEY]) or [DEV_INSECURE_KEY]
    return MultiFernet([Fernet(k.encode() if isinstance(k, str) else k) for k in keys])


class EncryptedTextField(models.TextField):
    """CharField-like field whose value is encrypted at rest. Stored as text."""

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value in (None, ""):
            return value
        return _cipher().encrypt(value.encode()).decode()

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return value
        try:
            return _cipher().decrypt(value.encode()).decode()
        except InvalidToken:
            return value  # legacy plaintext written before encryption was enabled
