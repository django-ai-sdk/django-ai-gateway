from __future__ import annotations

from django.apps import AppConfig


class GatewayConfig(AppConfig):
    name = "django_ai_gateway"
    label = "gateway"
    verbose_name = "AI Gateway"

    def ready(self) -> None:
        from django.core.checks import register

        from django_ai_gateway.checks import check_fernet_keys

        register(check_fernet_keys)

        from django_ai_gateway.audit import connect_sign_in_signals

        connect_sign_in_signals()
