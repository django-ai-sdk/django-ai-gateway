import asyncio
import gzip
import logging

import pytest
from aiohttp import ClientPayloadError
from multidict import CIMultiDict

from conftest import ECHO_INPUT_TOKENS, ECHO_OUTPUT_TOKENS, TOKEN, put_project

from django_ai_gateway.limits import LimitTracker
from django_ai_gateway.relay import create_app
from django_ai_gateway.snapshot import EndpointView

AUTH = {"Authorization": f"Bearer {TOKEN}"}
ANTHROPIC = {"x-api-key": TOKEN, "anthropic-version": "2023-06-01"}
CHAT = "/v1/chat/completions"


async def post(gateway, path=CHAT, scenario=None, **kwargs):
    headers = CIMultiDict(kwargs.pop("headers", AUTH))
    if scenario:
        headers["x-scenario"] = scenario
    return await gateway.post(path, headers=headers, **kwargs)


async def raw_status(gateway, path, auth=True):
    """Send the path exactly as written; HTTP clients normalize dot segments before sending."""
    reader, writer = await asyncio.open_connection(gateway.host, gateway.port)
    token = f"Authorization: Bearer {TOKEN}\r\n" if auth else ""
    writer.write(f"POST {path} HTTP/1.1\r\nHost: t\r\n{token}Content-Length: 2\r\nConnection: close\r\n\r\n{{}}".encode())
    status_line = await reader.readline()
    writer.close()
    return int(status_line.split()[1])


async def raw_reply(gateway, request_head, body=b"", *, read_body=False):
    reader, writer = await asyncio.open_connection(gateway.host, gateway.port)
    writer.write(request_head.encode() + body)
    reply = await asyncio.wait_for(reader.read() if read_body else reader.readline(), 3)
    writer.close()
    return int(reply.split()[1]), reply


class TestRouting:
    async def test_openai_strips_client_v1_and_swaps_key(self, gateway):
        seen = await (await post(gateway, json={"model": "chat"})).json()
        assert seen["path"] == "/a/v1/chat/completions"
        assert seen["headers"]["authorization"] == ["Bearer key-a"]
        assert seen["body"]["model"] == "a-model"

    async def test_anthropic_uses_x_api_key_and_full_path(self, gateway):
        seen = await (await post(gateway, "/v1/messages", json={"model": "m"}, headers=ANTHROPIC)).json()
        assert seen["path"] == "/claude/v1/messages"
        assert seen["headers"]["x-api-key"] == ["key-a"]
        assert "authorization" not in seen["headers"]

    async def test_schema_without_endpoint_is_404(self, gateway):
        response = await post(gateway, "/api/chat", json={})
        assert response.status == 404
        assert "Ollama" in await response.text()

    async def test_unknown_model_passes_through(self, gateway):
        seen = await (await post(gateway, json={"model": "gpt-x"})).json()
        assert seen["body"]["model"] == "gpt-x"

    async def test_swap_applies_to_next_call(self, gateway, store, make_project):
        put_project(store, make_project(provider="b"))
        seen = await (await post(gateway, json={"model": "pony-xs", "t": 0.3})).json()
        assert seen["path"] == "/b/v1/chat/completions"
        assert seen["headers"]["authorization"] == ["Bearer key-b"]
        assert seen["body"] == {"model": "openai/gpt-oss-120b:nitro", "t": 0.3}

    async def test_provider_gets_the_allowlisted_path_not_the_raw_one(self, gateway):
        head = f"POST /v1/chat/%63ompletions HTTP/1.1\r\nHost: t\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 2\r\nConnection: close\r\n\r\n"
        status, reply = await raw_reply(gateway, head, b"{}", read_body=True)
        assert status == 200
        assert b'"path": "/a/v1/chat/completions"' in reply

    async def test_mapped_body_keeps_non_ascii(self, gateway):
        seen = await (await post(gateway, json={"model": "chat", "c": "héllo"})).json()
        assert seen["body"]["c"] == "héllo"


class TestPathSafety:
    @pytest.mark.parametrize(
        "path",
        ["/v1/a/..%2F..%2Fx", "/v1/%2e%2e/x", "/v1/chat/completions/../../x", "/api/a/..%2Fdelete", "/v1/a%5cb"],
    )
    async def test_unsafe_paths_never_reach_the_provider(self, gateway, path, seen):
        assert await raw_status(gateway, path) in (400, 404)
        assert seen["hits"] == 0

    @pytest.mark.parametrize(
        ("method", "path"),
        [("DELETE", "/api/delete"), ("POST", "/api/pull"), ("POST", "/v1/files"), ("GET", "/v1/batches"), ("DELETE", "/v1/chat/completions")],
    )
    async def test_only_known_routes_are_served(self, gateway, method, path, seen):
        response = await gateway.request(method, path, headers=AUTH)
        assert response.status == 404
        assert seen["hits"] == 0

    async def test_encoded_traversal_is_400_before_auth(self, gateway):
        assert await raw_status(gateway, "/v1/..%2Fx", auth=False) == 400


class TestAuth:
    @pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer tök"}])
    async def test_rejects_bad_token(self, gateway, headers):
        assert (await post(gateway, json={}, headers=headers)).status == 401

    @pytest.mark.parametrize("headers", [{"Authorization": f"bearer {TOKEN}"}, {"Authorization": TOKEN}, {"x-api-key": TOKEN}])
    async def test_accepts_token_spellings(self, gateway, headers):
        assert (await post(gateway, json={}, headers=headers)).status == 200

    @pytest.mark.parametrize("where", ["query", "goog"])
    async def test_google_style_tokens_are_not_accepted(self, gateway, where):
        if where == "query":
            response = await gateway.get(f"/v1/models?key={TOKEN}")
        else:
            response = await gateway.get("/v1/models", headers={"x-goog-api-key": TOKEN})
        assert response.status == 401


    async def test_client_credentials_never_reach_the_provider(self, gateway):
        headers = {**AUTH, "api-key": "client-azure", "x-goog-api-key": "client-goog", "Proxy-Authorization": "Basic x", "Proxy-Foo": "1"}
        seen = await (await gateway.get(f"/v1/models?key={TOKEN}&x=1&KEY=2", headers=headers)).json()
        assert seen["query"] == "x=1"
        assert seen["headers"]["authorization"] == ["Bearer key-a"]
        for dropped in ("api-key", "x-goog-api-key", "proxy-authorization", "proxy-foo"):
            assert dropped not in seen["headers"]


class TestFidelity:
    async def test_query_passes_through_verbatim(self, gateway):
        seen = await (await gateway.get("/v1/models?x=1&x=2&y=a%20b", headers=AUTH)).json()
        assert seen["path"] == "/a/v1/models"
        assert seen["query"] == "x=1&x=2&y=a%20b"

    async def test_request_header_policy(self, gateway):
        headers = CIMultiDict(
            [
                *AUTH.items(),
                ("Cookie", "session=1"),
                ("X-Forwarded-For", "10.0.0.1"),
                ("OpenAI-Organization", "org-client"),
                ("TE", "trailers"),
                ("Connection", "x-private"),
                ("X-Private", "1"),
                ("Accept-Encoding", "gzip"),
                ("X-Keep", "yes"),
                ("X-Multi", "1"),
                ("X-Multi", "2"),
            ]
        )
        forwarded = (await (await post(gateway, json={}, headers=headers)).json())["headers"]
        for dropped in ("cookie", "x-forwarded-for", "openai-organization", "te", "x-private"):
            assert dropped not in forwarded
        assert forwarded["accept-encoding"] == ["identity"]
        assert forwarded["x-keep"] == ["yes"]
        assert forwarded["x-multi"] == ["1", "2"]

    async def test_empty_get_sends_no_body(self, gateway):
        forwarded = (await (await gateway.get("/v1/models", headers=AUTH)).json())["headers"]
        assert "content-type" not in forwarded

    async def test_reply_header_policy(self, gateway):
        response = await post(gateway, json={}, scenario="repeated-header")
        assert response.headers.getall("Link") == ["<a>", "<b>"]
        assert "Set-Cookie" not in response.headers
        assert "openai-organization" not in response.headers

    async def test_compressed_reply_passes_through(self, gateway):
        response = await post(gateway, json={}, scenario="gzip")
        assert response.headers["Content-Encoding"] == "gzip"
        assert await response.read() == b"hello"

    async def test_compressed_request_is_415(self, gateway, seen):
        headers = {**AUTH, "Content-Encoding": "gzip", "Content-Type": "application/json"}
        response = await gateway.post(CHAT, data=gzip.compress(b'{"stream":true}'), headers=headers)
        assert response.status == 415
        assert seen["hits"] == 0

    async def test_any_compressed_encoding_is_415(self, gateway, seen):
        headers = CIMultiDict([*AUTH.items(), ("Content-Encoding", "identity"), ("Content-Encoding", "gzip")])
        response = await gateway.post(CHAT, data=gzip.compress(b'{"stream":true}'), headers=headers)
        assert response.status == 415
        assert seen["hits"] == 0


class TestStreaming:
    async def test_streams_sse_and_forces_usage(self, gateway, writer, usage_rows):
        body = {"model": "chat", "stream": True, "stream_options": {"include_usage": False}}
        response = await post(gateway, json=body, scenario="stream")
        assert response.headers["content-type"].startswith("text/event-stream")
        assert (await response.text()).endswith("data: [DONE]\n\n")
        await writer.aflush()
        assert (usage_rows[0].input_tokens, usage_rows[0].output_tokens) == (11, 3)

    async def test_streams_without_buffering(self, gateway, seen):
        response = await post(gateway, json={}, scenario="gated")
        assert await asyncio.wait_for(response.content.readuntil(b"\n\n"), 2) == b"data: first\n\n"
        seen["gate"].set()
        assert await response.content.read() == b"data: second\n\n"

    async def test_client_disconnect_closes_provider(self, gateway, seen, caplog):
        response = await post(gateway, json={}, scenario="endless")
        await response.content.readuntil(b"\n\n")
        response.close()
        await asyncio.wait_for(seen["closed"].wait(), 3)
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    async def test_stalled_client_frees_provider_and_slot(self, gateway, store, make_project, seen):
        put_project(store, make_project(max_open_streams=1))
        reader, writer = await asyncio.open_connection(gateway.host, gateway.port)
        writer.write(f"POST {CHAT} HTTP/1.1\r\nHost: t\r\nAuthorization: Bearer {TOKEN}\r\nx-scenario: flood\r\nContent-Length: 2\r\n\r\n{{}}".encode())
        await asyncio.wait_for(seen["closed"].wait(), 5)
        assert (await post(gateway, json={})).status == 200
        writer.close()

    async def test_provider_break_cuts_client_stream(self, gateway):
        response = await post(gateway, json={}, scenario="breaks")
        with pytest.raises(ClientPayloadError):
            await response.read()


class TestProviderFailures:
    async def test_provider_down_is_502(self, gateway, store, make_project):
        put_project(store, make_project(endpoints={"OPENAI": EndpointView("http://127.0.0.1:9", "BEARER")}))
        response = await post(gateway, json={})
        assert response.status == 502
        assert "'a'" in await response.text()

    async def test_provider_silent_is_504(self, gateway):
        assert (await post(gateway, json={}, scenario="slow")).status == 504

    async def test_provider_error_passes_through(self, gateway):
        response = await post(gateway, json={}, scenario="failing")
        assert response.status == 503
        assert await response.json() == {"error": "overloaded"}

    async def test_redirect_is_returned_not_followed(self, gateway, seen):
        response = await post(gateway, json={}, scenario="redirect", allow_redirects=False)
        assert response.status == 302
        assert seen["hits"] == 1


class TestLimits:
    async def test_requests_per_minute(self, gateway, store, make_project):
        put_project(store, make_project(max_requests_per_minute=2))
        statuses = [(await post(gateway, json={})).status for _ in range(3)]
        assert statuses == [200, 200, 429]

    async def test_429_names_limit_and_retry_after(self, gateway, store, make_project):
        put_project(store, make_project(max_tokens_per_day=ECHO_INPUT_TOKENS + ECHO_OUTPUT_TOKENS - 1))
        await post(gateway, json={})
        response = await post(gateway, json={})
        assert response.status == 429
        assert "max_tokens_per_day" in await response.text()
        assert int(response.headers["Retry-After"]) > 0

    async def test_open_streams(self, gateway, store, make_project, seen):
        put_project(store, make_project(max_open_streams=1))
        first = await post(gateway, json={}, scenario="gated")
        await first.content.readuntil(b"\n\n")
        assert (await post(gateway, json={})).status == 429
        seen["gate"].set()
        await first.read()
        assert (await post(gateway, json={})).status == 200

    async def test_too_large_body_releases_the_slot(self, aiohttp_client, store, writer, make_project):
        put_project(store, make_project(max_open_streams=1))
        app = create_app(store, LimitTracker(), writer, read_timeout=0.3, max_body_bytes=10, start_background_tasks=False)
        gateway = await aiohttp_client(app)
        assert (await post(gateway, data=b"x" * 100)).status == 413
        assert (await post(gateway, json={})).status == 200

    async def test_oversized_content_length_is_413_without_reading(self, aiohttp_client, store, writer, seen):
        app = create_app(store, LimitTracker(), writer, read_timeout=5, max_body_bytes=10, start_background_tasks=False)
        gateway = await aiohttp_client(app)
        head = f"POST {CHAT} HTTP/1.1\r\nHost: t\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 1000\r\nConnection: close\r\n\r\n"
        status, _ = await raw_reply(gateway, head, b"{}")
        assert status == 413
        assert seen["hits"] == 0

    async def test_slow_request_body_is_408_and_frees_slot(self, gateway, store, make_project, seen):
        put_project(store, make_project(max_open_streams=1))
        head = f"POST {CHAT} HTTP/1.1\r\nHost: t\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 10\r\nConnection: close\r\n\r\n"
        status, _ = await raw_reply(gateway, head, b"{}")
        assert status == 408
        assert seen["hits"] == 0
        assert (await post(gateway, json={})).status == 200

    async def test_error_before_provider_answers_is_500_and_frees_slot(self, gateway, store, make_project, caplog):
        class Broken(dict):
            def get(self, *args):
                raise RuntimeError("boom")

        put_project(store, make_project(aliases=Broken(), max_open_streams=1))
        assert (await post(gateway, json={"model": "chat"})).status == 500
        assert "UnboundLocalError" not in caplog.text
        put_project(store, make_project(max_open_streams=1))
        assert (await post(gateway, json={})).status == 200


class TestUsage:
    async def test_records_one_row_per_call(self, gateway, writer, usage_rows):
        await post(gateway, json={"model": "chat"})
        await post(gateway, json={}, headers={"Authorization": "Bearer wrong"})
        await writer.aflush()
        assert len(usage_rows) == 1
        row = usage_rows[0]
        assert (row.project_id, row.provider, row.model, row.provider_model) == (1, "a", "chat", "a-model")
        assert (row.input_tokens, row.output_tokens, row.status_code) == (ECHO_INPUT_TOKENS, ECHO_OUTPUT_TOKENS, 200)


class TestLogs:
    async def test_logs_hold_no_secrets(self, gateway, caplog):
        caplog.set_level(logging.INFO, logger="gateway")
        await gateway.get("/v1/models", headers=AUTH)
        await post(gateway, json={}, headers={"Authorization": "Bearer wrong"})
        lines = [r.getMessage() for r in caplog.records if r.name.startswith("gateway")]
        assert any(" 200 " in line for line in lines)
        assert any(" 401 " in line for line in lines)
        for secret in (TOKEN, "wrong", "key-a"):
            assert not any(secret in line for line in lines)


async def test_health(gateway):
    assert (await gateway.get("/healthz")).status == 200
