from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.apps import AppConfig

if TYPE_CHECKING:
    from allauth.mfa.models import Authenticator
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.http import HttpRequest


def record_authenticator(action: str) -> Any:
    def receiver(
        sender: object,
        request: HttpRequest,
        user: AbstractBaseUser,
        authenticator: Authenticator,
        **kwargs: Any,
    ) -> None:
        from django_ai_gateway.audit import record_event
        from django_ai_gateway.models import AuditSource

        kind = authenticator.get_type_display()
        record_event(
            action,
            source=AuditSource.SIGN_IN,
            request=request,
            user=user,
            changes={"authenticator": [kind, None] if action.endswith("removed") else [None, kind]},
        )

    return receiver


def on_locked_out(sender: object, request: HttpRequest, username: str, **kwargs: Any) -> None:
    from django_ai_gateway.audit import record_event
    from django_ai_gateway.models import AuditSource

    record_event(
        "locked_out", source=AuditSource.SIGN_IN, request=request, actor_name=(username or "")[:150]
    )


class DemoConfig(AppConfig):
    name = "demo"

    def ready(self) -> None:
        from allauth.mfa.signals import (
            authenticator_added,
            authenticator_removed,
            authenticator_reset,
        )
        from axes.signals import user_locked_out

        for signal, action in (
            (authenticator_added, "authenticator_added"),
            (authenticator_removed, "authenticator_removed"),
            (authenticator_reset, "recovery_codes_reset"),
        ):
            signal.connect(record_authenticator(action), weak=False, dispatch_uid=f"demo_{action}")
        user_locked_out.connect(on_locked_out, dispatch_uid="demo_locked_out")
