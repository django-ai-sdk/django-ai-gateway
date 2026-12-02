from __future__ import annotations

import logging
from functools import cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

log = logging.getLogger("gateway")

UNREADABLE = None


@cache
def get_fernet() -> MultiFernet:
    """Fernet keys come from GATEWAY_FERNET_KEYS, newest first; the newest encrypts."""
    keys = settings.GATEWAY_FERNET_KEYS
    if not keys:
        raise ImproperlyConfigured("GATEWAY_FERNET_KEYS is empty; set it to encrypt provider keys.")
    return MultiFernet([Fernet(key) for key in keys])


class EncryptedField(models.TextField):
    def from_db_value(self, value: str | None, expression: Any, connection: Any) -> str | None:
        if not value:
            return value
        try:
            return get_fernet().decrypt(value.encode()).decode()
        except InvalidToken:
            log.error("a provider key cannot be decrypted with GATEWAY_FERNET_KEYS")
            return UNREADABLE

    def get_prep_value(self, value: Any) -> str | None:
        value = super().get_prep_value(value)
        if not value:
            return value
        return get_fernet().encrypt(value.encode()).decode()
