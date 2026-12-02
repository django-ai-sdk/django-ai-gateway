from __future__ import annotations

import hashlib
import json
from typing import Any

import orjson


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogateescape")).hexdigest()


def parse_json(raw: bytes) -> object:
    try:
        return orjson.loads(raw)
    except orjson.JSONDecodeError:
        pass
    try:
        return json.loads(raw)
    except ValueError:
        return None


def dump_json(data: dict[str, object]) -> bytes:
    try:
        return orjson.dumps(data)
    except TypeError:
        # orjson refuses integers beyond 64 bits; the standard library does not.
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def get_nested(data: dict[str, Any], *keys: str) -> Any:
    value: Any = data
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def get_first_dict(*values: Any) -> dict[str, Any] | None:
    return next((value for value in values if isinstance(value, dict)), None)
