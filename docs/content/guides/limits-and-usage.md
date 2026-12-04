---
title: Limits and usage
sidebar:
  order: 2
---

Each project has four limits, and the gateway records every call. Set the limits on the **Limits** tab of the project page.

## Limits

| Limit               | New projects | What it counts                                            |
| ------------------- | ------------ | --------------------------------------------------------- |
| Open streams        | 20           | Calls of this project that are running at the same time   |
| Requests per minute | 600          | Calls started in the last 60 seconds                      |
| Tokens per day      | no limit     | Input and output tokens since midnight UTC                |
| Tokens per month    | no limit     | Input and output tokens since the first of the month, UTC |

An empty field means no limit. When a project reaches a limit, the gateway answers 429 without calling the provider. The body names the limit, for example `max_requests_per_minute reached`, and the `Retry-After` header gives the seconds until the limit allows calls again.

![The Limits tab of a project: each limit with how much of it is in use](../screenshots/project-limits.png)

The gateway checks the token limits before a call and counts its tokens after the call ends. A call that starts under the limit runs to its end, so a project can go over its token limit by the size of the calls that were running when it reached it.

### One proxy process

The proxy counts open streams, requests and tokens in memory, in its own process. Run one proxy process. A second process would keep its own counts, and each project could then use each limit twice. Running more than one process needs shared counters first.

When the proxy starts, it reads the tokens of the current day and month from the database, so token limits survive a restart.

## What the gateway records

For every call that passes the key, route and limit checks, the proxy records:

- the project and the provider;
- the model name the app sent and the one the provider got;
- input and output tokens, as the provider reported them;
- the status code, the duration and the start time.

That includes calls the provider rejected and calls that ended in 502 or 504. Calls the gateway refused itself, such as 401 or 429, are not recorded.

The proxy writes these rows in the background, in batches, once a second. It also adds each call to a daily total per project, provider and model, which the dashboard and the token limits read. The queue holds 10,000 rows. When the database falls that far behind, the proxy drops rows and logs a warning.

### Tokens

The gateway reads the token counts from the provider's reply. For OpenAI-style streams, it sets `stream_options.include_usage` to true in the request, so the provider sends a last chunk with the counts. The app receives that chunk as well. For JSON replies over 8 MiB the gateway does not count tokens. A call without counts is recorded with empty token fields.

## Usage in the dashboard

- **Overview** shows calls, tokens and failed calls for the last 24 hours, 7 days or 30 days.
- **Usage** lists every call, newest first. Filter it by project, provider, model and status code, over 24 hours, 7 days, 30 days or all time.
- A project's **Overview** tab shows today's calls, tokens, error rate and p50 and p95 latency, the use of its token limits, a 14-day token chart and its five most used models this month.

![The Usage page: every call with its project, provider, model, tokens, duration and result](../screenshots/usage.png)

![A project's Overview tab: today's tokens against its limits, top models and tokens per day](../screenshots/project-overview.png)

## Usage on the command line

`report_usage` prints calls and tokens, grouped by project, model or provider:

```sh
uv run python demo/manage.py report_usage --by model --since 2026-11-01
```

See [Commands](../reference/commands.md) for its options.
