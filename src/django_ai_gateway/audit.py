from __future__ import annotations

import getpass
import logging
from typing import TYPE_CHECKING, Any

from django_ai_gateway.models import AuditEvent, AuditSource

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.db import models
    from django.http import HttpRequest

log = logging.getLogger("gateway.audit")


def record_event(
    action: str,
    *,
    source: str,
    request: HttpRequest | None = None,
    user: AbstractBaseUser | AnonymousUser | None = None,
    actor_name: str = "",
    target: models.Model | None = None,
    target_name: str = "",
    changes: Mapping[str, list[Any]] | None = None,
) -> AuditEvent:
    if user is None and request is not None:
        user = getattr(request, "user", None)
    actor = user if user is not None and user.is_authenticated else None
    event = AuditEvent.objects.create(
        actor=actor,
        actor_name=actor_name or (actor.get_username() if actor else ""),
        source=source,
        action=action,
        target_type=(target._meta.model_name or "") if target is not None else "",
        target_id=target.pk if target is not None else None,
        target_name=target_name or (str(target) if target is not None else ""),
        changes=dict(changes or {}),
        ip_address=(request.META.get("REMOTE_ADDR") or None) if request is not None else None,
    )
    log.info(
        "user=%s action=%s %s=%s at=%s",
        event.actor_name or "-",
        action,
        event.target_type or "target",
        getattr(target, "slug", event.target_name) or "-",
        event.created_at.isoformat(timespec="seconds"),
    )
    return event


def record_command(
    action: str,
    target: models.Model | None = None,
    changes: Mapping[str, list[Any]] | None = None,
) -> AuditEvent:
    return record_event(
        action,
        source=AuditSource.COMMAND,
        actor_name=f"{getpass.getuser()} (command line)",
        target=target,
        changes=changes,
    )


def get_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, list[Any]]:
    return {
        key: [before.get(key), after.get(key)]
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def on_logged_in(
    sender: object, request: HttpRequest, user: AbstractBaseUser, **kwargs: Any
) -> None:
    record_event("login", source=AuditSource.SIGN_IN, request=request, user=user)


def on_logged_out(
    sender: object, request: HttpRequest, user: AbstractBaseUser | None, **kwargs: Any
) -> None:
    if user is not None:
        record_event("logout", source=AuditSource.SIGN_IN, request=request, user=user)


def on_login_failed(
    sender: object,
    credentials: Mapping[str, Any],
    request: HttpRequest | None = None,
    **kwargs: Any,
) -> None:
    username = next(
        (str(credentials[key]) for key in ("username", "login", "email") if credentials.get(key)),
        "",
    )
    record_event(
        "login_failed",
        source=AuditSource.SIGN_IN,
        request=request,
        actor_name=username[:150],
    )


def connect_sign_in_signals() -> None:
    from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed

    user_logged_in.connect(on_logged_in, dispatch_uid="gateway_audit_logged_in")
    user_logged_out.connect(on_logged_out, dispatch_uid="gateway_audit_logged_out")
    user_login_failed.connect(on_login_failed, dispatch_uid="gateway_audit_login_failed")
