from __future__ import annotations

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
