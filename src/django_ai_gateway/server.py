from __future__ import annotations

import argparse
import os
import ssl
import sys

import django
import uvloop
from aiohttp import web
from django.conf import settings


def run(host: str, port: int, tls_cert: str = "", tls_key: str = "") -> None:
    from django_ai_gateway.limits import LimitTracker
    from django_ai_gateway.relay import create_app
    from django_ai_gateway.snapshot import SnapshotStore
    from django_ai_gateway.usage import UsageWriter

    tls = None
    if tls_cert:
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(tls_cert, tls_key)
    app = create_app(
        SnapshotStore(),
        LimitTracker(),
        UsageWriter(),
        settings.GATEWAY_READ_TIMEOUT_SECONDS,
        total_timeout=settings.GATEWAY_TOTAL_TIMEOUT_SECONDS,
        max_body_bytes=settings.GATEWAY_MAX_BODY_BYTES,
        max_provider_connections=settings.GATEWAY_MAX_PROVIDER_CONNECTIONS,
    )
    web.run_app(
        app,
        loop=uvloop.new_event_loop(),
        host=host,
        port=port,
        ssl_context=tls,
        # aiohttp's access log writes the query string, which can hold a ?key= token.
        access_log=None,
        print=lambda message: print(message.splitlines()[0], flush=True),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the gateway proxy.")
    parser.add_argument("--host", default=os.environ.get("GATEWAY_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("GATEWAY_PORT", "8080")))
    parser.add_argument("--tls-cert", default=os.environ.get("GATEWAY_TLS_CERT", ""))
    parser.add_argument("--tls-key", default=os.environ.get("GATEWAY_TLS_KEY", ""))
    options = parser.parse_args(argv)
    if not os.environ.get("DJANGO_SETTINGS_MODULE"):
        parser.exit(
            2, "Set DJANGO_SETTINGS_MODULE, for example: DJANGO_SETTINGS_MODULE=demo.settings\n"
        )
    # Like uvicorn: the settings module is found from the directory the command runs in.
    sys.path.insert(0, os.getcwd())
    django.setup()
    run(options.host, options.port, options.tls_cert, options.tls_key)


if __name__ == "__main__":
    main()
