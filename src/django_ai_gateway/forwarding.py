from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import unquote

from multidict import CIMultiDict
from yarl import URL

from django_ai_gateway.models import ApiStyle, AuthScheme
from django_ai_gateway.utils import apply_merge_patch, dump_json, parse_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from multidict import CIMultiDictProxy

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
TOKEN_HEADERS = frozenset({"authorization", "x-api-key", "x-goog-api-key", "api-key"})
TOKEN_QUERY_PARAMS = frozenset({"key"})
NOT_FORWARDED = (
    HOP_BY_HOP
    | TOKEN_HEADERS
    | {
        "host",
        "content-length",
        "content-encoding",
        "accept-encoding",
        "cookie",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-port",
        "x-forwarded-proto",
        "x-real-ip",
        # These name the client's own OpenAI account, not the provider key.
        "openai-organization",
        "openai-project",
    }
)
REPLY_NOT_FORWARDED = HOP_BY_HOP | {
    "content-length",
    "set-cookie",
    "location",
    "alt-svc",
    "openai-organization",
    "openai-project",
    "anthropic-organization-id",
}
STRIPPED_CLIENT_PREFIX = {ApiStyle.OPENAI: "/v1"}
ALLOWED_ROUTES: dict[ApiStyle, frozenset[tuple[str, str]]] = {
    ApiStyle.OPENAI: frozenset(
        {
            ("POST", "/v1/chat/completions"),
            ("POST", "/v1/completions"),
            ("POST", "/v1/responses"),
            ("POST", "/v1/embeddings"),
            ("POST", "/v1/images/generations"),
            ("POST", "/v1/images/edits"),
            ("POST", "/v1/images/variations"),
            ("POST", "/v1/audio/transcriptions"),
            ("POST", "/v1/audio/translations"),
            ("POST", "/v1/audio/speech"),
            ("GET", "/v1/models"),
        }
    ),
    ApiStyle.ANTHROPIC: frozenset(
        {
            ("POST", "/v1/messages"),
            ("POST", "/v1/messages/count_tokens"),
            ("GET", "/v1/models"),
        }
    ),
    ApiStyle.OLLAMA: frozenset(
        {
            ("POST", "/api/chat"),
            ("POST", "/api/generate"),
            ("POST", "/api/embed"),
            ("POST", "/api/embeddings"),
            ("POST", "/api/show"),
            ("GET", "/api/tags"),
        }
    ),
}
UNSAFE_PATH = re.compile(r"%2e|%2f|%5c|\\|(^|/)\.{1,2}(/|$)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class RewrittenBody:
    body: bytes
    model: str
    provider_model: str


def detect_api_style(headers: CIMultiDictProxy[str], method: str, path: str) -> ApiStyle | None:
    """The style that serves this route. Only GET /v1/models is shared: the Anthropic header decides."""
    styles = [style for style, routes in ALLOWED_ROUTES.items() if (method, path) in routes]
    if len(styles) > 1:
        return ApiStyle.ANTHROPIC if "anthropic-version" in headers else ApiStyle.OPENAI
    return styles[0] if styles else None


def is_unsafe_path(raw_path: str) -> bool:
    return bool(UNSAFE_PATH.search(raw_path))


def is_compressed(headers: CIMultiDictProxy[str]) -> bool:
    return any(
        coding.strip().lower() not in ("", "identity")
        for value in headers.getall("content-encoding", [])
        for coding in value.split(",")
    )


def read_token(headers: CIMultiDictProxy[str]) -> str:
    if authorization := headers.get("authorization"):
        scheme, _, token = authorization.partition(" ")
        return token.strip() if scheme.lower() == "bearer" else authorization.strip()
    return headers.get("x-api-key", "")


def get_connection_listed_headers(headers: CIMultiDictProxy[str]) -> set[str]:
    return {
        name.strip().lower()
        for value in headers.getall("connection", [])
        for name in value.split(",")
    }


def get_headers_without(
    headers: CIMultiDictProxy[str], dropped: frozenset[str]
) -> CIMultiDict[str]:
    dropped = dropped | get_connection_listed_headers(headers)
    return CIMultiDict(
        (name, value)
        for name, value in headers.items()
        if (lowered := name.lower()) not in dropped and not lowered.startswith("proxy-")
    )


def build_provider_headers(
    headers: CIMultiDictProxy[str], auth_scheme: str, api_key: str
) -> CIMultiDict[str]:
    forwarded = get_headers_without(headers, NOT_FORWARDED)
    forwarded["Accept-Encoding"] = "identity"
    if api_key:
        if auth_scheme == AuthScheme.X_API_KEY:
            forwarded["x-api-key"] = api_key
        else:
            forwarded["Authorization"] = f"Bearer {api_key}"
    return forwarded


def build_reply_headers(headers: CIMultiDictProxy[str]) -> CIMultiDict[str]:
    return get_headers_without(headers, REPLY_NOT_FORWARDED)


def get_query_without_tokens(raw_query: str) -> str:
    return "&".join(
        param
        for param in raw_query.split("&")
        if unquote(param.partition("=")[0]).lower() not in TOKEN_QUERY_PARAMS
    )


def build_provider_url(base_url: str, api_style: str, path: str, raw_query: str) -> URL:
    prefix = STRIPPED_CLIENT_PREFIX.get(api_style, "")
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        path = path[len(prefix) :]
    query = get_query_without_tokens(raw_query)
    return URL(base_url.rstrip("/") + path + (f"?{query}" if query else ""), encoded=True)


def get_rewritten_body(
    body: bytes,
    api_style: str,
    get_provider_model: Callable[[str], str],
    get_parameters: Callable[[str], tuple[Mapping[str, object], ...]] = lambda model: (),
) -> RewrittenBody:
    data = parse_json(body) if body else None
    if not isinstance(data, dict):
        return RewrittenBody(body, "", "")
    requested = data.get("model")
    model = requested if isinstance(requested, str) else ""
    provider_model = get_provider_model(model) if model else ""
    changed = provider_model != model
    for patch in get_parameters(model) if model else ():
        data = apply_merge_patch(data, patch)
        changed = True
    if changed:
        data["model"] = provider_model
    if api_style == ApiStyle.OPENAI and data.get("stream") is True:
        options = data.get("stream_options")
        if not isinstance(options, dict) or options.get("include_usage") is not True:
            data["stream_options"] = {
                **(options if isinstance(options, dict) else {}),
                "include_usage": True,
            }
            changed = True
    if not changed:
        return RewrittenBody(body, model, provider_model)
    return RewrittenBody(dump_json(data), model, provider_model)
