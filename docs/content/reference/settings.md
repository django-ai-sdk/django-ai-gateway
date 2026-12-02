---
title: Settings
sidebar:
  order: 1
---

`demo/settings.py` reads these values from the environment and from `demo/.env`. In a project of your own, set the `GATEWAY_*` Django settings however you like. The gateway reads them from Django settings and has no defaults of its own for them.

## Required

| Setting               | What                                                                                                                                                          |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SECRET_KEY`          | Django's secret key. Required unless `DEBUG` is on.                                                                                                           |
| `GATEWAY_FERNET_KEYS` | Fernet keys that encrypt provider keys, comma-separated, newest first. Always required: the system check `django_ai_gateway.E001` fails without a usable key. |

## Django and the dashboard

| Setting                    | Default                                        | What                                                                                                         |
| -------------------------- | ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `DEBUG`                    | false                                          | Django's debug mode. Off also marks the session and CSRF cookies as https-only.                              |
| `DATABASE_URL`             | SQLite file `db.sqlite3`                       | The database, as a URL.                                                                                      |
| `ALLOWED_HOSTS`            | `localhost`, `127.0.0.1`, `admin.gateway.test` | Host names the dashboard answers.                                                                            |
| `CSRF_TRUSTED_ORIGINS`     | `https://admin.gateway.test`                   | Origins the dashboard accepts form posts from.                                                               |
| `GATEWAY_BEHIND_TLS_PROXY` | false                                          | Trust `X-Forwarded-Proto` from a TLS proxy. Set it only behind portside or another TLS proxy.                |
| `GATEWAY_PUBLIC_URL`       | `http://localhost:8080`                        | The proxy address apps call. The dashboard puts it in its snippets.                                          |
| `GATEWAY_REQUIRE_MFA`      | true                                           | Staff need a passkey or an authenticator app before they can use the dashboard.                              |
| `GATEWAY_WEBAUTHN_RP_ID`   | the request's host                             | The passkey relying party ID. Set it, for example to `admin.gateway.test`, to tie passkeys to one host name. |
| `GATEWAY_WEBAUTHN_RP_NAME` | `AI Gateway`                                   | The name the browser shows when it creates a passkey.                                                        |
| `SECURE_SSL_REDIRECT`      | false                                          | Redirect http to https. Turn it on in production.                                                            |
| `SECURE_HSTS_SECONDS`      | 0                                              | HSTS lifetime in seconds. Set it in production.                                                              |

## The proxy

| Setting                            | Default                                          | What                                                                                                                                                        |
| ---------------------------------- | ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GATEWAY_READ_TIMEOUT_SECONDS`     | 300                                              | How long the provider may stay silent before the gateway answers 504. The same limit applies to a client that sends its body or reads the reply too slowly. |
| `GATEWAY_TOTAL_TIMEOUT_SECONDS`    | 900                                              | The longest a call to a provider may take.                                                                                                                  |
| `GATEWAY_MAX_BODY_BYTES`           | 16 MiB                                           | The largest request body. Larger bodies get 413.                                                                                                            |
| `GATEWAY_MAX_PROVIDER_CONNECTIONS` | 1000                                             | Open connections to providers, per proxy process.                                                                                                           |
| `GATEWAY_PLAIN_HTTP_HOSTS`         | `localhost`, `127.0.0.1`, `host.docker.internal` | Hosts an endpoint may reach over plain http. Every other endpoint must use https.                                                                           |
| `GATEWAY_LOG_LEVEL`                | INFO                                             | Level of the `gateway` logger.                                                                                                                              |
| `GATEWAY_CALL_LOG_LEVEL`           | INFO                                             | Level of `gateway.calls`, the one-line-per-call log. WARNING turns it off and saves about 5% CPU.                                                           |

These four are read by the `gateway` command only, from the environment or as command-line options:

| Variable           | Option       | Default     | What                                                               |
| ------------------ | ------------ | ----------- | ------------------------------------------------------------------ |
| `GATEWAY_HOST`     | `--host`     | `127.0.0.1` | The address the proxy listens on. The Docker image sets `0.0.0.0`. |
| `GATEWAY_PORT`     | `--port`     | 8080        | The port the proxy listens on.                                     |
| `GATEWAY_TLS_CERT` | `--tls-cert` | none        | A certificate file. With a key, the proxy serves https.            |
| `GATEWAY_TLS_KEY`  | `--tls-key`  | none        | The certificate's private key.                                     |

## Fixed in demo/settings.py

These are not read from the environment. Change them in the file.

| Setting                                   | Value                              | What                                                   |
| ----------------------------------------- | ---------------------------------- | ------------------------------------------------------ |
| `AXES_FAILURE_LIMIT`, `AXES_COOLOFF_TIME` | 5, 1 hour                          | Failed passwords before a lock, and how long it lasts. |
| `AXES_LOCKOUT_PARAMETERS`                 | IP address and username            | What a lock applies to.                                |
| `ACCOUNT_RATE_LIMITS`                     | `login_failed: 10/m/ip,5/300s/key` | allauth's limits on failed logins.                     |
| `SESSION_COOKIE_AGE`                      | 8 hours                            | The longest a session lasts.                           |
| `MFA_SUPPORTED_TYPES`                     | passkeys, TOTP, recovery codes     | The second factors the dashboard offers.               |
| `MFA_TOTP_ISSUER`                         | `AI Gateway`                       | The name authenticator apps show.                      |
