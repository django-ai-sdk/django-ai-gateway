---
title: Django AI Gateway
---

Django AI Gateway is a self-hosted LLM gateway, built in Django. It works with [django-ai-sdk](https://github.com/django-ai-sdk/django-ai-sdk) and any app that speaks the OpenAI, Anthropic or Ollama API. Each project gets one virtual key. Apps send every model call to one URL with that key. The gateway sends the call to the project's active provider with the project's own key for that provider, and streams the reply back unchanged. You switch a project to another provider in the dashboard, and the proxy uses it within a second.

:::caution[Alpha]
- **Expect breaking changes.** APIs will shift as we find better patterns.
- **Migrations might be reset.** Don't rely on database schema stability between versions.
- **Not for production.** Use this for experimentation, prototypes, and side projects. Keep critical workloads elsewhere.
- **Watch the repo.** Things change quickly. Star & watch to stay in the loop.
- **Your feedback shapes the gateway.** Break things, open issues, tell us what hurts.

We'd love to have you along for the ride, just keep your seatbelt on.
:::

![The dashboard overview: calls, tokens, failures and response time, tokens per project, the projects closest to a limit and recent failures](screenshots/overview.png)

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
