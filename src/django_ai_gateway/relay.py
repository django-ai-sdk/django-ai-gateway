from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector, web
from asgiref.sync import sync_to_async

from django_ai_gateway.forwarding import (
    build_provider_headers,
    build_provider_url,
    build_reply_headers,
    detect_api_style,
    get_rewritten_body,
    is_compressed,
    is_unsafe_path,
    read_token,
)
from django_ai_gateway.limits import LimitExceededError, LimitTracker
from django_ai_gateway.metering import Meter
from django_ai_gateway.models import Usage
from django_ai_gateway.snapshot import SnapshotStore
from django_ai_gateway.usage import UsageWriter, load_token_totals

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable

    from django_ai_gateway.forwarding import RewrittenBody
    from django_ai_gateway.limits import LimitSlot
    from django_ai_gateway.snapshot import EndpointView, ProjectView

LOGGED_PATH_LENGTH = 200
MODEL_NAME_LENGTH = 200

log = logging.getLogger("gateway")
calls_log = logging.getLogger("gateway.calls")

STORE = web.AppKey("store", SnapshotStore)
LIMIT_TRACKER = web.AppKey("limit_tracker", LimitTracker)
WRITER = web.AppKey("writer", UsageWriter)
SESSION = web.AppKey("session", ClientSession)
CLIENT_TIMEOUT = web.AppKey("client_timeout", float)


async def handle(request: web.Request) -> web.StreamResponse:
    started = time.monotonic()
    api_style = detect_api_style(request.headers, request.method, request.path)
    project = request.app[STORE].current.get_project(read_token(request.headers))
    status = 0
    try:
        if is_unsafe_path(request.rel_url.raw_path):
            raise web.HTTPBadRequest(text="path not allowed")
        if project is None:
            raise web.HTTPUnauthorized(text="invalid virtual key")
        if api_style is None:
            raise web.HTTPNotFound(text=f"{request.method} {request.path} is not served")
        endpoint = project.get_endpoint(api_style)
        if endpoint is None:
            raise web.HTTPNotFound(
                text=f"provider {project.provider!r} has no {api_style.label} endpoint"
            )
        if is_compressed(request.headers):
            raise web.HTTPUnsupportedMediaType(text="compressed request bodies are not accepted")
        if (request.content_length or 0) > request.client_max_size:
            raise web.HTTPRequestEntityTooLarge(
                max_size=request.client_max_size, actual_size=request.content_length or 0
            )
        try:
            slot = request.app[LIMIT_TRACKER].acquire(project)
        except LimitExceededError as error:
            raise web.HTTPTooManyRequests(
                text=f"{error.limit} reached", headers={"Retry-After": str(error.retry_after)}
            ) from None
        response = await relay(request, project, endpoint, api_style, slot)
        status = response.status
        return response
    except web.HTTPException as error:
        status = error.status
        raise
    finally:
        calls_log.info(
            "%s %s %s %s -> %s %s %.0fms",
            project.slug if project else "-",
            request.method,
            request.rel_url.raw_path[:LOGGED_PATH_LENGTH],
            api_style.label if api_style else "-",
            project.provider if project else "-",
            status or "error",
            (time.monotonic() - started) * 1000,
        )


async def relay(
    request: web.Request,
    project: ProjectView,
    endpoint: EndpointView,
    api_style: str,
    slot: LimitSlot,
) -> web.StreamResponse:
    started_at = datetime.now(UTC)
    started = time.monotonic()
    client_timeout = request.app[CLIENT_TIMEOUT]
    body: RewrittenBody | None = None
    meter: Meter | None = None
    status = 500
    try:
        body = get_rewritten_body(
            await read_body(request, client_timeout),
            api_style,
            project.get_provider_model,
            project.get_parameters,
        )
        try:
            reply = await request.app[SESSION].request(
                request.method,
                build_provider_url(
                    endpoint.base_url,
                    api_style,
                    request.path,
                    request.rel_url.raw_query_string,
                ),
                headers=build_provider_headers(
                    request.headers, endpoint.auth_scheme, project.api_key
                ),
                data=body.body or None,
                allow_redirects=False,
            )
        # aiohttp timeouts are ClientErrors too, so TimeoutError goes first.
        except TimeoutError:
            status = 504
            raise web.HTTPGatewayTimeout(text=f"provider {project.provider!r} timed out") from None
        except ClientError:
            status = 502
            raise web.HTTPBadGateway(text=f"provider {project.provider!r} unreachable") from None

        status = reply.status
        meter = Meter(whole_body=reply.content_type == "application/json")
        async with reply:
            response = web.StreamResponse(
                status=reply.status, reason=reply.reason, headers=build_reply_headers(reply.headers)
            )
            await response.prepare(request)
            try:
                async for chunk in reply.content.iter_any():
                    meter.feed(chunk)
                    if not await send_to_client(response.write(chunk), client_timeout):
                        log.info("%s: client left or stalled mid-stream", project.slug)
                        reply.close()
                        cut_client_stream(request)
                        return response
            except (TimeoutError, ClientError) as error:
                log.warning(
                    "%s: provider broke mid-stream: %s", project.slug, error or type(error).__name__
                )
                cut_client_stream(request)
                return response
            except asyncio.CancelledError:
                reply.close()
                raise
            if not await send_to_client(response.write_eof(), client_timeout):
                cut_client_stream(request)
            return response
    finally:
        usage = meter.get_usage() if meter else None
        slot.release(usage)
        if body is not None:
            request.app[WRITER].record(
                Usage(
                    project_id=project.id,
                    provider=project.provider,
                    model=body.model[:MODEL_NAME_LENGTH],
                    provider_model=body.provider_model[:MODEL_NAME_LENGTH],
                    input_tokens=usage.input_tokens if usage else None,
                    output_tokens=usage.output_tokens if usage else None,
                    status_code=status,
                    duration_ms=round((time.monotonic() - started) * 1000),
                    started_at=started_at,
                )
            )


async def read_body(request: web.Request, timeout: float) -> bytes:
    try:
        async with asyncio.timeout(timeout):
            return await request.read()
    except TimeoutError:
        raise web.HTTPRequestTimeout(text="request body arrived too slowly") from None


async def send_to_client(write: Awaitable[Any], timeout: float) -> bool:
    try:
        async with asyncio.timeout(timeout):
            await write
    except (ConnectionError, TimeoutError):
        return False
    return True


def cut_client_stream(request: web.Request) -> None:
    if request.transport is not None:
        request.transport.close()


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def create_app(
    store: SnapshotStore,
    tracker: LimitTracker,
    writer: UsageWriter,
    read_timeout: float,
    *,
    total_timeout: float | None = None,
    max_body_bytes: int = 16 * 1024**2,
    max_provider_connections: int = 1000,
    start_background_tasks: bool = True,
) -> web.Application:
    app = web.Application(client_max_size=max_body_bytes)
    app[STORE] = store
    app[LIMIT_TRACKER] = tracker
    app[WRITER] = writer
    app[CLIENT_TIMEOUT] = read_timeout

    async def session_ctx(app: web.Application) -> AsyncIterator[None]:
        app[SESSION] = ClientSession(
            connector=TCPConnector(limit=max_provider_connections, limit_per_host=0),
            auto_decompress=False,
            timeout=ClientTimeout(total=total_timeout, sock_connect=10, sock_read=read_timeout),
        )
        yield
        await app[SESSION].close()

    async def background_ctx(app: web.Application) -> AsyncIterator[None]:
        await store.arefresh()
        now = datetime.now(UTC)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        totals = await sync_to_async(load_token_totals)(today, today.replace(day=1))
        for project_id, (tokens_today, tokens_this_month) in totals.items():
            tracker.seed(project_id, tokens_today, tokens_this_month)
        refresher = asyncio.create_task(store.arun())
        writer.start()
        yield
        refresher.cancel()
        await asyncio.gather(refresher, return_exceptions=True)
        await writer.aclose()

    app.cleanup_ctx.append(session_ctx)
    if start_background_tasks:
        app.cleanup_ctx.append(background_ctx)
    app.router.add_get("/healthz", health)
    app.router.add_route("*", "/{tail:.*}", handle)
    return app
