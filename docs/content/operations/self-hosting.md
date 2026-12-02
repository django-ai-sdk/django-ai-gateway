---
title: Self-hosting
sidebar:
  order: 1
---

The gateway is a Django app, `django_ai_gateway`. To host it, you make a Django project that installs the app, as `demo/` in this repository does. The Docker image runs `demo/` itself, so you can also deploy that image and configure it through environment variables.

## Install

```sh
pip install django-ai-gateway
```

:::caution[Placeholder release]
Version 0.0.1 on PyPI is a placeholder. Until the first real release, install from a checkout of this repository, for example `pip install ./django-ai-gateway`.
:::

The package needs Python 3.13 or newer and Django 5.2, 6.0 or 6.1. It brings aiohttp, cryptography, orjson and uvloop. Sign-in is up to your project: `demo/` uses django-allauth with MFA, django-axes, django-environ, uvicorn and whitenoise, from the `demo` dependency group.

## Start from demo/

Copy `demo/settings.py`, `demo/urls.py` and `demo/asgi.py` into your project and change what you need. The settings file holds the parts the gateway depends on:

- `INSTALLED_APPS` with `django_ai_gateway`, `allauth`, `allauth.account`, `allauth.mfa` and `axes`, next to Django's auth, contenttypes, sessions, messages, staticfiles and humanize apps. The app label is `gateway`, so its tables start with `gateway_`.
- The middleware for allauth, axes and whitenoise, and the two authentication backends.
- The allauth settings: username sign-in, no signup, passkey sign-in, and `ACCOUNT_ADAPTER`, `ACCOUNT_FORMS`, `MFA_ADAPTER` and `MFA_FORMS` pointing at classes in `demo/auth.py`, and its `SecondFactorMiddleware`, which sends staff without a passkey or authenticator app to the MFA page.
- Every `GATEWAY_*` setting. The gateway reads them from Django settings and has no defaults of its own for them.
- `LOGGING` for the `gateway`, `gateway.calls` and `gateway.audit` loggers.

`demo/urls.py` puts the allauth pages at `/login/`, `/logout/`, `/reauthenticate/` and `/mfa/`, and the dashboard at the root with `include("django_ai_gateway.urls")`. There is no Django admin.

The [settings reference](../reference/settings.md) lists every setting the demo reads.

## Two processes

The proxy and the dashboard are two processes of the same Django project, with the same settings and the same database.

```sh
python manage.py migrate
DJANGO_SETTINGS_MODULE=yourproject.settings gateway   # the proxy, port 8080
uvicorn demo.asgi:application --port 8000    # the dashboard
```

Replace `demo.asgi` with your own project's module. Run `collectstatic` before the dashboard starts. whitenoise then serves the dashboard's CSS and scripts, so neither Docker nor the server needs Node.

The proxy listens on `127.0.0.1` unless you pass `--host` or set `GATEWAY_HOST`. It takes `--port` or `GATEWAY_PORT`, and serves TLS itself when you pass `--tls-cert` and `--tls-key` or set `GATEWAY_TLS_CERT` and `GATEWAY_TLS_KEY`. Run one proxy process: the limits are counted in its memory. See [Limits and usage](../guides/limits-and-usage.md#one-proxy-process).

## Database

The demo uses SQLite by default, in WAL mode, so the dashboard can read while the proxy writes usage. Set `DATABASE_URL` to use another database. The usage writer adds to the daily totals with `INSERT ... ON CONFLICT ... DO UPDATE`, which SQLite and PostgreSQL support. For PostgreSQL, install a driver such as psycopg.

## Docker

`demo/Dockerfile` builds an image of `demo/`. It installs the locked dependencies with uv, runs `collectstatic` at build time, and runs as a user without root rights, with uid 10001. It starts the proxy by default.

`compose.yaml` runs two services from that image:

- `dashboard` applies migrations, then runs uvicorn on `127.0.0.1:8000`. It is healthy once no migration is left.
- `proxy` runs `gateway` on `127.0.0.1:8080`. It starts when the dashboard is healthy.

The containers read `demo/.env`, keep the SQLite database in the `data` volume, and run with a read-only file system, all Linux capabilities dropped and `no-new-privileges`. They publish ports on 127.0.0.1 only.

`compose.override.yaml` is for local development behind portside. It serves both processes over TLS on `*.gateway.test`, with the certificate from `just certs`.

## Production checklist

- Set `SECRET_KEY` and `GATEWAY_FERNET_KEYS`, and keep a copy of the Fernet keys outside the server.
- Leave `DEBUG` off. With `DEBUG` off, the session and CSRF cookies are only sent over https.
- Serve both processes over https, either with `GATEWAY_TLS_CERT` and uvicorn's `--ssl-certfile`, or behind a TLS proxy.
- Behind a TLS proxy, set `GATEWAY_BEHIND_TLS_PROXY=true` for the dashboard, and start uvicorn with `--proxy-headers --forwarded-allow-ips <proxy address>`. axes reads the client address from `REMOTE_ADDR`, and uvicorn sets it from the proxy's headers only for the addresses you trust.
- Set `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to the dashboard's host name.
- Set `GATEWAY_PUBLIC_URL` to the address apps call, so the dashboard snippets show it.
- Set `GATEWAY_WEBAUTHN_RP_ID` to the dashboard's host name, so passkeys stay valid if a second host name points at it.
- Set `SECURE_SSL_REDIRECT=true` and `SECURE_HSTS_SECONDS`.
- Keep the dashboard off the public internet if you can. Apps need only the proxy.

See [Security](security.md) for what each of these protects.
