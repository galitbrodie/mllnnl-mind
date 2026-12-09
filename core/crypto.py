"""Encryption for platform access tokens stored in the database.

Tokens are encrypted with Fernet (AES + HMAC). Keys come from the
TOKEN_ENCRYPTION_KEYS environment variable; the first key encrypts and every
key can decrypt, so keys can be rotated without downtime.
"""

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


def _fernet() -> MultiFernet:
    keys = settings.TOKEN_ENCRYPTION_KEYS
    if not keys:
        raise ImproperlyConfigured("TOKEN_ENCRYPTION_KEYS is not set")
    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


class EncryptedTextField(models.TextField):
    """A text field that is stored encrypted and read back as plain text."""

    def get_prep_value(self, value):
        if value in (None, ""):
            return value
        return encrypt(value)

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return value
        return decrypt(value)
