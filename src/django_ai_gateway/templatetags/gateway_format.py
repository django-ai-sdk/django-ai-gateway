from __future__ import annotations

import json
from http import HTTPStatus
from urllib.parse import urlsplit

from django import template
from django.conf import settings

register = template.Library()

COMPACT_STEPS = ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K"))


@register.filter
def compact(value: int | None) -> str:
    if value is None:
        return "–"
    for size, suffix in COMPACT_STEPS:
        if abs(value) >= size:
            return f"{value / size:.1f}".removesuffix(".0") + suffix
    return f"{value:,}"


@register.filter
def duration(milliseconds: int | None) -> str:
    if milliseconds is None:
        return "–"
    if milliseconds < 1000:
        return f"{milliseconds} ms"
    return f"{milliseconds / 1000:.1f} s"


@register.filter
def status_text(code: int) -> str:
    try:
        return HTTPStatus(code).phrase
    except ValueError:
        return ""


@register.simple_tag
def gateway_host() -> str:
    return urlsplit(settings.GATEWAY_PUBLIC_URL).netloc


@register.filter
def as_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


AUDIT_ACTIONS = {
    "create": "Created",
    "change": "Changed",
    "rename": "Renamed",
    "limits": "Changed limits",
    "parameters": "Changed model parameters",
    "connect": "Added a provider",
    "replace_key": "Replaced a provider key",
    "disconnect": "Removed a provider",
    "activate": "Switched provider",
    "issue_virtual_key": "Issued a virtual key",
    "disable": "Disabled",
    "enable": "Enabled",
    "delete": "Deleted",
    "login": "Signed in",
    "logout": "Signed out",
    "login_failed": "Sign-in failed",
    "locked_out": "Locked out",
    "authenticator_added": "Added a sign-in method",
    "authenticator_removed": "Removed a sign-in method",
    "recovery_codes_reset": "Made new recovery codes",
    "rotate_keys": "Re-encrypted provider keys",
    "seed_demo": "Loaded demo data",
}


@register.filter
def audit_action(action: str) -> str:
    return AUDIT_ACTIONS.get(action, action.replace("_", " ").capitalize())


@register.filter
def audit_value(value: object) -> str:
    if value is None:
        return "–"
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    return as_json(value)
