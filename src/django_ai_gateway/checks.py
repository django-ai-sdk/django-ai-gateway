from __future__ import annotations

from typing import Any

from django.core.checks import Error
from django.core.exceptions import ImproperlyConfigured


def check_fernet_keys(**kwargs: Any) -> list[Error]:
    from django_ai_gateway.fields import get_fernet

    try:
        get_fernet()
    except (ImproperlyConfigured, ValueError, TypeError) as error:
        return [
            Error(
                f"GATEWAY_FERNET_KEYS is not usable: {error}",
                hint='Generate one with: python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"',
                id="django_ai_gateway.E001",
            )
        ]
    return []
