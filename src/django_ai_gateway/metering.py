from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeGuard

from django_ai_gateway.utils import get_first_dict, get_nested, parse_json

# OpenAI streams carry "usage":null in every chunk; only a usage object is worth parsing.
USAGE_MARKERS = (b'"usage":{', b'"usage": {', b"eval_count")

MAX_TOKEN_COUNT = 2**31
CACHED_INPUT_FIELDS = ("cache_read_input_tokens", "cache_creation_input_tokens")
UNMETERED_ABOVE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int | None
    output_tokens: int | None


class Meter:
    def __init__(self, whole_body: bool = False) -> None:
        self._whole_body = whole_body
        self._body_chunks: list[bytes] = []
        self._body_size = 0
        self._pending = b""
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None

    def feed(self, chunk: bytes) -> None:
        if self._whole_body:
            self._body_size += len(chunk)
            if self._body_size <= UNMETERED_ABOVE_BYTES:
                self._body_chunks.append(chunk)
            else:
                self._body_chunks = []
        else:
            data = self._pending + chunk if self._pending else chunk
            if any(marker in data for marker in USAGE_MARKERS):
                *lines, self._pending = data.split(b"\n")
                for line in lines:
                    self.read_line(line)
            else:
                self._pending = get_unfinished_line(data)
        if len(self._pending) > UNMETERED_ABOVE_BYTES:
            self._pending = b""

    def get_usage(self) -> TokenUsage | None:
        if self._body_chunks:
            self.read_json(b"".join(self._body_chunks))
            self._body_chunks = []
        if self._pending:
            self.read_line(self._pending)
            self._pending = b""
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return TokenUsage(self.input_tokens, self.output_tokens)

    def read_line(self, line: bytes) -> None:
        line = line.strip()
        if line.startswith(b"data:"):
            line = line[5:].strip()
        if not line.startswith(b"{") or not any(marker in line for marker in USAGE_MARKERS):
            return
        self.read_json(line)

    def read_json(self, data_bytes: bytes) -> None:
        data = parse_json(data_bytes)
        if isinstance(data, dict):
            self.read_usage(data)

    def read_usage(self, data: dict[str, Any]) -> None:
        usage = get_first_dict(
            data.get("usage"),
            get_nested(data, "message", "usage"),
            get_nested(data, "response", "usage"),
        )
        if usage is not None:
            input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
            if is_token_count(input_tokens):
                # Anthropic counts cached prompt tokens separately; they are input all the same.
                cached = (usage.get(name) for name in CACHED_INPUT_FIELDS)
                input_tokens += sum(count for count in cached if is_token_count(count))
            self.set_token_counts(
                input_tokens, usage.get("completion_tokens", usage.get("output_tokens"))
            )
        self.set_token_counts(data.get("prompt_eval_count"), data.get("eval_count"))

    def set_token_counts(self, input_tokens: Any, output_tokens: Any) -> None:
        if is_token_count(input_tokens):
            self.input_tokens = input_tokens
        if is_token_count(output_tokens):
            self.output_tokens = output_tokens


def is_token_count(value: Any) -> TypeGuard[int]:
    return type(value) is int and 0 <= value < MAX_TOKEN_COUNT


def get_unfinished_line(data: bytes) -> bytes:
    return data[data.rfind(b"\n") + 1 :]
