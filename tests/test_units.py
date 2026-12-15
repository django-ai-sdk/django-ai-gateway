import json
from datetime import UTC, datetime
from types import MappingProxyType

import pytest

from multidict import CIMultiDict, CIMultiDictProxy

from django_ai_gateway.forwarding import build_provider_url, detect_api_style, get_rewritten_body, is_compressed
from django_ai_gateway.limits import LimitExceededError, LimitTracker
from django_ai_gateway.metering import Meter, TokenUsage
from django_ai_gateway.models import ApiStyle
from django_ai_gateway.snapshot import ProjectView
from django_ai_gateway.usage import UsageWriter


def feed(chunks):
    meter = Meter()
    for chunk in chunks:
        meter.feed(chunk)
    return meter.get_usage()


class TestMeter:
    def test_openai_stream_usage_chunk_split_across_reads(self):
        body = b'data: {"choices":[{"delta":{}}]}\n\ndata: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":3}}\n\ndata: [DONE]\n\n'
        assert feed([body[:40], body[40:75], body[75:]]) == TokenUsage(11, 3)

    def test_openai_responses_completed_event(self):
        event = {"type": "response.completed", "response": {"usage": {"input_tokens": 9, "output_tokens": 4}}}
        assert feed([b"event: response.completed\ndata: " + json.dumps(event).encode() + b"\n\n"]) == TokenUsage(9, 4)

    def test_anthropic_stream_input_then_output(self):
        start = {"type": "message_start", "message": {"usage": {"input_tokens": 26, "output_tokens": 1}}}
        delta = {"type": "message_delta", "usage": {"output_tokens": 74}}
        lines = [f"event: x\ndata: {json.dumps(start)}\n\n", f"event: y\ndata: {json.dumps(delta)}\n\n"]
        assert feed([line.encode() for line in lines]) == TokenUsage(26, 74)

    def test_ollama_ndjson_done_line(self):
        lines = b'{"message":{"content":"hi"},"done":false}\n{"done":true,"prompt_eval_count":12,"eval_count":30}\n'
        assert feed([lines]) == TokenUsage(12, 30)

    def test_pretty_printed_plain_json(self):
        body = json.dumps({"id": "x", "usage": {"prompt_tokens": 5, "completion_tokens": 2}}, indent=2).encode()
        meter = Meter(whole_body=True)
        meter.feed(body[:20])
        meter.feed(body[20:])
        assert meter.get_usage() == TokenUsage(5, 2)

    def test_keyword_split_across_chunks(self):
        body = b'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n'
        split = body.index(b"usage") + 2
        assert feed([body[:split], body[split:]]) == TokenUsage(4, 2)

    def test_no_usage(self):
        assert feed([b'data: {"choices":[]}\n\n', b"not json"]) is None


class TestForwarding:
    def test_openai_client_v1_is_replaced_by_base_url(self):
        url = build_provider_url("https://openrouter.ai/api/v1", ApiStyle.OPENAI, "/v1/chat/completions", "")
        assert str(url) == "https://openrouter.ai/api/v1/chat/completions"

    def test_gemini_style_base_url(self):
        url = build_provider_url("https://g.test/v1beta/openai/", ApiStyle.OPENAI, "/v1/chat/completions", "")
        assert str(url) == "https://g.test/v1beta/openai/chat/completions"

    def test_other_schemas_keep_full_path(self):
        url = build_provider_url("https://api.anthropic.com", ApiStyle.ANTHROPIC, "/v1/messages", "")
        assert str(url) == "https://api.anthropic.com/v1/messages"

    def test_v1beta_is_not_mistaken_for_v1(self):
        url = build_provider_url("https://x.test/v1", ApiStyle.OPENAI, "/v1beta/x", "")
        assert str(url) == "https://x.test/v1/v1beta/x"

    def test_token_query_params_are_dropped(self):
        url = build_provider_url("https://x.test", ApiStyle.OLLAMA, "/api/tags", "a=1&key=vk&%6Bey=vk&b=2")
        assert str(url) == "https://x.test/api/tags?a=1&b=2"

    @pytest.mark.parametrize(("values", "expected"), [([], False), (["identity"], False), (["identity, gzip"], True), (["identity", "br"], True)])
    def test_is_compressed_reads_every_content_encoding(self, values, expected):
        headers = CIMultiDictProxy(CIMultiDict(("Content-Encoding", value) for value in values))
        assert is_compressed(headers) is expected

    def test_include_usage_added_once_and_merged(self):
        prepared = get_rewritten_body(b'{"model":"m","stream":true,"stream_options":{"x":1}}', ApiStyle.OPENAI, str)
        assert json.loads(prepared.body)["stream_options"] == {"x": 1, "include_usage": True}
        opted_out = b'{"model":"m","stream":true,"stream_options":{"include_usage":false}}'
        forced = get_rewritten_body(opted_out, ApiStyle.OPENAI, str).body
        assert json.loads(forced)["stream_options"] == {"include_usage": True}

    def test_anthropic_stream_body_untouched(self):
        body = b'{"model":"m","stream":true}'
        assert get_rewritten_body(body, ApiStyle.ANTHROPIC, str).body == body

    def test_non_json_body_untouched(self):
        assert get_rewritten_body(b"\x1f\x8b gzip", ApiStyle.OPENAI, str).body == b"\x1f\x8b gzip"


def project(**limits):
    return ProjectView(1, "acme", "p", "a", "", MappingProxyType({}), MappingProxyType({}), **limits)


class TestLimits:
    def test_rpm_window_slides(self):
        clock = [1_000.0]
        limits = LimitTracker(clock=lambda: clock[0])
        acme = project(max_requests_per_minute=1)
        limits.acquire(acme).release(None)
        with pytest.raises(LimitExceededError) as error:
            limits.acquire(acme)
        assert error.value.retry_after == 60
        clock[0] += 60
        limits.acquire(acme)

    def test_month_resets(self):
        clock = [datetime(2026, 1, 31, 23, 59, tzinfo=UTC).timestamp()]
        limits = LimitTracker(clock=lambda: clock[0])
        acme = project(max_tokens_per_month=10)
        limits.acquire(acme).release(TokenUsage(8, 4))
        with pytest.raises(LimitExceededError, match="max_tokens_per_month"):
            limits.acquire(acme)
        clock[0] += 120
        limits.acquire(acme)

    def test_release_is_idempotent(self):
        limits = LimitTracker()
        acme = project(max_open_streams=1)
        slot = limits.acquire(acme)
        slot.release(None)
        slot.release(None)
        limits.acquire(acme)
        with pytest.raises(LimitExceededError):
            limits.acquire(acme)


class TestUsageWriter:
    async def test_full_queue_drops_and_counts(self):
        writer = UsageWriter(write_batch=None, max_queue=2)
        for _ in range(5):
            writer.record(object())
        assert writer.dropped == 3

    async def test_batches_and_survives_write_errors(self, caplog):
        written, calls = [], []

        async def write(rows):
            calls.append(len(rows))
            if len(calls) == 1:
                raise RuntimeError("database down")
            written.extend(rows)

        writer = UsageWriter(write_batch=write, batch_size=2)
        for row in range(5):
            writer.record(row)
        await writer.aflush()
        assert calls == [2, 2, 1]
        assert written == [2, 3, 4]
        assert "2 rows lost" in caplog.text


def test_meter_ignores_impossible_token_counts():
    from django_ai_gateway.metering import Meter

    meter = Meter(whole_body=True)
    meter.feed(b'{"usage": {"input_tokens": -5, "output_tokens": 3000000000, "cache_read_input_tokens": "x"}}')
    assert meter.get_usage() is None
    meter = Meter(whole_body=True)
    meter.feed(b'{"usage": {"input_tokens": 10, "output_tokens": true, "cache_read_input_tokens": "x"}}')
    usage = meter.get_usage()
    assert usage is not None and (usage.input_tokens, usage.output_tokens) == (10, None)


def test_gateway_command_needs_settings_module(monkeypatch, capsys):
    from django_ai_gateway.server import main

    monkeypatch.delenv("DJANGO_SETTINGS_MODULE")
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
    assert "DJANGO_SETTINGS_MODULE" in capsys.readouterr().err


class TestModelParameters:
    def test_merge_patch_merges_nested_and_removes_null(self):
        from django_ai_gateway.utils import apply_merge_patch

        body = {"temperature": 0.9, "chat_template_kwargs": {"foo": 1}, "top_p": 0.5}
        patch = {"chat_template_kwargs": {"enable_thinking": False}, "top_p": None, "temperature": 0.2}
        assert apply_merge_patch(body, patch) == {
            "temperature": 0.2,
            "chat_template_kwargs": {"foo": 1, "enable_thinking": False},
        }
        assert body["top_p"] == 0.5

    def test_gateway_parameters_win_and_layers_apply_in_order(self):
        import orjson

        layers = ({"reasoning_effort": "high", "temperature": 0.2}, {"reasoning_effort": "low"})
        body = b'{"model":"pony-m","reasoning_effort":"medium","stream":true}'
        rewritten = get_rewritten_body(body, ApiStyle.OPENAI, lambda m: "gpt-oss-120b", lambda m: layers)
        data = orjson.loads(rewritten.body)
        assert data["reasoning_effort"] == "low" and data["temperature"] == 0.2
        assert data["model"] == "gpt-oss-120b" and data["stream"] is True
        assert data["stream_options"] == {"include_usage": True}

    def test_no_parameters_keeps_the_body(self):
        body = b'{"model": "x",  "messages": []}'
        assert get_rewritten_body(body, ApiStyle.OPENAI, str, lambda m: ()).body == body

    def test_parameters_cannot_set_model_or_stream(self):
        from django.core.exceptions import ValidationError

        from django_ai_gateway.models import validate_parameters

        for bad in ({"model": "x"}, {"stream": False}, [1], "x"):
            with pytest.raises(ValidationError):
                validate_parameters(bad)
        validate_parameters({"chat_template_kwargs": {"enable_thinking": False}})


ANTHROPIC_HEADERS = CIMultiDictProxy(CIMultiDict({"anthropic-version": "2023-06-01"}))
NO_HEADERS = CIMultiDictProxy(CIMultiDict())


@pytest.mark.parametrize(
    ("headers", "method", "path", "expected"),
    [
        (NO_HEADERS, "POST", "/v1/chat/completions", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/embeddings", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/images/generations", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/images/edits", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/images/variations", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/audio/transcriptions", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/audio/translations", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/audio/speech", ApiStyle.OPENAI),
        (NO_HEADERS, "POST", "/v1/messages", ApiStyle.ANTHROPIC),
        (NO_HEADERS, "POST", "/api/chat", ApiStyle.OLLAMA),
        (NO_HEADERS, "GET", "/api/tags", ApiStyle.OLLAMA),
        (NO_HEADERS, "GET", "/v1/models", ApiStyle.OPENAI),
        (ANTHROPIC_HEADERS, "GET", "/v1/models", ApiStyle.ANTHROPIC),
        (ANTHROPIC_HEADERS, "POST", "/v1/chat/completions", ApiStyle.OPENAI),
        (NO_HEADERS, "GET", "/api/chat", None),
        (NO_HEADERS, "POST", "/v1/files", None),
    ],
)
def test_the_route_decides_the_api_style(headers, method, path, expected):
    assert detect_api_style(headers, method, path) == expected
