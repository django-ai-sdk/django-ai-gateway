---
title: Django AI Gateway
---

Django AI Gateway is the LLM gateway for [django-ai-sdk](https://github.com/django-ai-sdk/django-ai-sdk). Each project gets one virtual key. Apps send every model call to one URL with that key. The gateway sends the call to the project's active provider with the project's own key for that provider, and streams the reply back unchanged. You switch a project to another provider in the dashboard, and the proxy uses it within a second.

:::caution[Alpha]
The gateway is alpha. Version 0.0.1 on PyPI is a placeholder, so run it from a checkout of this repository until the first real release.
:::

## Getting started

::::cards
:::card[Quick start]{href="getting-started/quickstart.md"}
Run the proxy and the dashboard, with Docker or uv
:::

:::card[Point apps at the gateway]{href="getting-started/connect-apps.md"}
django-ai-sdk, the OpenAI and Anthropic packages, curl
:::

:::card[Providers and switching]{href="guides/providers.md"}
Endpoints, model aliases and the switch
:::

:::card[Limits and usage]{href="guides/limits-and-usage.md"}
Rate and token limits, and what the gateway records
:::

:::card[Self-hosting]{href="operations/self-hosting.md"}
Install the package in a Django project of your own
:::

:::card[Security]{href="operations/security.md"}
Keys, sign-in and what the proxy forwards
:::

:::card[Settings]{href="reference/settings.md"}
Every setting with its default
:::

:::card[Commands]{href="reference/commands.md"}
`issue_virtual_key`, `rotate_keys`, `report_usage`
:::
::::

## How it fits together

The gateway is one Django project that runs as two processes.

- **The proxy** runs with the `gateway` command. It is an aiohttp server that handles every model call. It reads its configuration from a copy in memory, never from the database during a call. It checks the database for changes once a second and writes usage in the background.
- **The dashboard** runs with uvicorn. It has Django pages for providers, projects, keys, limits and usage. Only active staff users can sign in, and by default they need a passkey or an authenticator app.

Both processes share one database. The dashboard writes configuration, and the proxy reads it.
