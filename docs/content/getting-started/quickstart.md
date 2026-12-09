---
title: Quick start
sidebar:
  order: 1
---

This page runs the gateway from a checkout, sets up one provider and one project, and sends a call through the proxy.

You need [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/). The Docker route also needs Docker. The gateway needs Python 3.13 or newer, and uv installs it when it is missing.

## Configure

The example project in `demo/` reads its settings from `demo/.env`. Start from the example file:

```sh
cp demo/.env.example demo/.env
```

Fill in the two empty values:

- `SECRET_KEY`: Django's secret key. Generate one with `uv run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`.
- `GATEWAY_FERNET_KEYS`: the key that encrypts provider keys in the database. Generate one with `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

Keep the Fernet key safe. Without it, the gateway cannot read the provider keys it stored.

## Run

::::tabs
:::tab[uv]
```sh
just migrate
uv run python demo/manage.py createsuperuser
just serve        # the proxy on http://localhost:8080
just dashboard    # the dashboard on http://localhost:8000, in a second terminal
```

Open the dashboard at `http://localhost:8000`, not `http://127.0.0.1:8000`. Browsers allow passkeys over plain http only on `localhost`.
:::

:::tab[Docker]
```sh
docker compose -f compose.yaml up -d --build
docker compose -f compose.yaml exec dashboard python demo/manage.py createsuperuser
```

The dashboard applies migrations first. The proxy then listens on `127.0.0.1:8080` and the dashboard on `127.0.0.1:8000`. Both keep the SQLite database in the `data` volume.
:::

:::tab[Docker with portside]
`just up` also reads `compose.override.yaml`. That file serves the proxy at `https://inference.gateway.test` and the dashboard at `https://admin.gateway.test` through portside, a local TLS proxy that must already run on the Docker network `shared-network`.

Once, create the certificate with mkcert and add the host names:

```sh
just certs
echo "127.0.0.1 gateway.test inference.gateway.test admin.gateway.test" | sudo tee -a /etc/hosts
```

Then:

```sh
just up
docker compose exec dashboard python demo/manage.py createsuperuser
```

The `.test` names are reserved and never resolve on the public internet.
:::
::::

## Sign in

Sign in on `/login/` with the superuser. The dashboard sends you to **Passkeys and 2FA** until the account has a passkey or an authenticator app. Add one there and save the ten recovery codes it creates. The [security page](../operations/security.md#signing-in) has the details.

## Try it with demo data

To look around before you connect a real provider, fill an empty database with demo data:

```sh
just seed
```

It adds four providers, five projects with limits and 30 days of calls, and prints each project's virtual key. The provider keys are made up, so calls through the proxy only work for the Ollama project, and only with a local Ollama. It refuses to run on a database that already has gateway data. `just seed --reset` deletes that data first.

## Add a provider

A provider is one API you send calls to, such as OpenAI, Anthropic, OpenRouter or a local Ollama. Only a superuser can add one.

1. Open **Providers** and add one with a name and a slug.
2. Add an endpoint for each API style the provider speaks: OpenAI-compatible, Anthropic-compatible or Ollama. Enter the base URL exactly as the provider documents it, for example `https://openrouter.ai/api/v1`, and pick how it takes its key: `Authorization: Bearer` or `x-api-key`.
3. Optionally, add model aliases. An alias maps the name an app sends, such as `pony-xs`, to the name this provider uses, such as `openai/gpt-oss-120b:nitro`.

[Providers and switching](../guides/providers.md) explains each field.

## Add a project

A project is one app or one customer. Open **Projects** and add one with a name, a slug, a provider and the project's own API key for that provider. The provider becomes the project's active provider.

When you save, the dashboard shows the project's virtual key once, with code snippets that already contain it. Copy the key now. The gateway stores only its hash, so it cannot show the key again. You can issue a new key at any time, and the new key replaces the old one.

## Send a call

```sh
curl http://localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer <virtual key>" \
  -H "Content-Type: application/json" \
  -d '{"model": "pony-xs", "messages": [{"role": "user", "content": "Hello"}]}'
```

Use a model name the provider knows, or one of its aliases. Use `https://inference.gateway.test` instead of `http://localhost:8080` behind portside. The call appears under **Usage** in the dashboard within a few seconds.

Next: [point your apps at the gateway](connect-apps.md).
