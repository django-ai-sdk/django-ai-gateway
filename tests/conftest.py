import asyncio
import gzip
import json
from types import MappingProxyType

import pytest
from aiohttp import web
from multidict import CIMultiDict

from django_ai_gateway.fields import get_fernet
from django_ai_gateway.limits import LimitTracker
from django_ai_gateway.models import AuthScheme, DailyUsage, ApiStyle
from django_ai_gateway.utils import hash_token
from django_ai_gateway.relay import create_app
from django_ai_gateway.snapshot import EndpointView, ProjectView, Snapshot, SnapshotStore
from django_ai_gateway.usage import UsageWriter

TOKEN = "vk_test0001_secret"
ECHO_INPUT_TOKENS, ECHO_OUTPUT_TOKENS = 7, 5


@pytest.fixture(autouse=True)
def fernet_keys(settings):
    settings.GATEWAY_FERNET_KEYS = ["7Y0wzz4lDRUbTkVdBOhSsLr8dMOavB46Z0VAWB5U3Uk="]
    get_fernet.cache_clear()
    yield settings
    get_fernet.cache_clear()


@pytest.fixture
def seen():
    return {"hits": 0, "gate": asyncio.Event(), "closed": asyncio.Event()}


@pytest.fixture
async def provider_server(aiohttp_server, seen):
    async def echo(request):
        seen["hits"] += 1
        body = await request.read()
        return web.json_response(
            {
                "path": request.rel_url.raw_path,
                "query": request.rel_url.raw_query_string,
                "headers": {name.lower(): request.headers.getall(name) for name in request.headers},
                "body": json.loads(body) if body else None,
                "usage": {"prompt_tokens": ECHO_INPUT_TOKENS, "completion_tokens": ECHO_OUTPUT_TOKENS},
            }
        )

    async def stream(request):
        response = web.StreamResponse(headers={"content-type": "text/event-stream"})
        await response.prepare(request)
        for i in range(3):
            await response.write(f'data: {{"choices":[{{"delta":{{"content":"{i}"}}}}]}}\n\n'.encode())
        await response.write(b'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":3}}\n\n')
        await response.write(b"data: [DONE]\n\n")
        return response

    async def gated(request):
        response = web.StreamResponse(headers={"content-type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b"data: first\n\n")
        await seen["gate"].wait()
        await response.write(b"data: second\n\n")
        return response

    async def endless(request):
        response = web.StreamResponse()
        await response.prepare(request)
        try:
            for _ in range(500):
                await response.write(b"data: tick\n\n")
                await asyncio.sleep(0.01)
        except (ConnectionError, asyncio.CancelledError):
            seen["closed"].set()
            raise
        return response

    async def flood(request):
        response = web.StreamResponse()
        await response.prepare(request)
        try:
            while True:
                await response.write(b"x" * 65536)
        except (ConnectionError, asyncio.CancelledError):
            seen["closed"].set()
            raise

    async def breaks(request):
        response = web.StreamResponse()
        await response.prepare(request)
        await response.write(b"data: partial\n\n")
        request.transport.close()
        return response

    async def two_cookies(request):
        return web.Response(
            headers=CIMultiDict(
                [("Link", "<a>"), ("Link", "<b>"), ("Set-Cookie", "c=1"), ("openai-organization", "org-provider")]
            )
        )

    async def redirect(request):
        seen["hits"] += 1
        raise web.HTTPFound("/a/v1/elsewhere")

    async def slow(request):
        await asyncio.sleep(1)
        return web.Response()

    async def gzipped(request):
        return web.Response(body=gzip.compress(b"hello"), headers={"Content-Encoding": "gzip"})

    async def failing(request):
        return web.json_response({"error": "overloaded"}, status=503)

    scenarios = {
        "stream": stream,
        "gated": gated,
        "endless": endless,
        "flood": flood,
        "breaks": breaks,
        "repeated-header": two_cookies,
        "redirect": redirect,
        "slow": slow,
        "gzip": gzipped,
        "failing": failing,
    }

    async def dispatch(request):
        return await scenarios.get(request.headers.get("x-scenario"), echo)(request)

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", dispatch)
    return await aiohttp_server(app)


@pytest.fixture
def make_project(provider_server):
    base = str(provider_server.make_url("")).rstrip("/")

    def make(provider="a", **overrides):
        endpoints = {
            ApiStyle.OPENAI: EndpointView(f"{base}/{provider}/v1", AuthScheme.BEARER),
            ApiStyle.ANTHROPIC: EndpointView(f"{base}/claude", AuthScheme.X_API_KEY),
        }
        aliases = {
            "a": {"chat": "a-model"},
            "b": {"chat": "b-model", "pony-xs": "openai/gpt-oss-120b:nitro"},
        }.get(provider, {})
        fields = {
            "id": 1,
            "slug": "acme",
            "virtual_key_prefix": "test0001",
            "provider": provider,
            "api_key": f"key-{provider}",
            "endpoints": MappingProxyType(endpoints),
            "aliases": MappingProxyType(aliases),
        }
        return ProjectView(**(fields | overrides))

    return make


@pytest.fixture
def store(make_project):
    store = SnapshotStore()
    store.current = Snapshot(MappingProxyType({hash_token(TOKEN): make_project()}))
    return store


@pytest.fixture
def usage_rows():
    return []


@pytest.fixture
def writer(usage_rows):
    async def collect(rows):
        usage_rows.extend(rows)

    return UsageWriter(write_batch=collect)


@pytest.fixture
async def gateway(aiohttp_client, store, writer):
    app = create_app(store, LimitTracker(), writer, read_timeout=0.3, start_background_tasks=False)
    return await aiohttp_client(app)


def put_project(store, project):
    store.current = Snapshot(MappingProxyType({hash_token(TOKEN): project}))


STAFF_PASSWORD = "a-long-test-password-1"


def add_totp(user):
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

    secret = generate_totp_secret()
    TOTP.activate(user, secret)
    return secret


@pytest.fixture
def admin_user(db, django_user_model):
    user = django_user_model.objects.create_superuser("admin", "admin@example.com", STAFF_PASSWORD)
    add_totp(user)
    return user


def store_calls(rows):
    from django_ai_gateway.models import Usage

    Usage.objects.bulk_create(rows)
    DailyUsage.objects.add_calls(rows)
    return rows


def store_call(**fields):
    from django_ai_gateway.models import Usage

    return store_calls([Usage(**fields)])[0]
