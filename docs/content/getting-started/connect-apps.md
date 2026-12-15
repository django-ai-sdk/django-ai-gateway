---
title: Point apps at the gateway
sidebar:
  order: 2
---

An app talks to the gateway as it would talk to the provider. It changes two values: the base URL becomes the gateway's address, and the API key becomes the project's virtual key. The examples below use `https://inference.gateway.test`. Use your own `GATEWAY_PUBLIC_URL`, which is `http://localhost:8080` by default.

The dashboard shows these snippets with the project's URL and key filled in, right after it issues a key.

## django-ai-sdk

Set the generator's URL and key in the app's environment or Django settings:

| Generator                                                                 | Settings                                                                                                     |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `openai_chat`, `openai_responses_chat`, `openrouter_chat`, `mistral_chat` | `*_API_URL=https://inference.gateway.test/v1`, `*_API_KEY=<virtual key>`                                     |
| `anthropic_chat`                                                          | environment variables `ANTHROPIC_BASE_URL=https://inference.gateway.test`, `ANTHROPIC_API_KEY=<virtual key>` |
| `ollama_chat`                                                             | `OLLAMA_API_URL=https://inference.gateway.test`, environment variable `OLLAMA_API_KEY=<virtual key>`         |

For the OpenAI generators that is:

```sh
OPENAI_API_URL=https://inference.gateway.test/v1
OPENAI_API_KEY=<virtual key>
```

The SDK's [generators page](https://django-ai-sdk.github.io/django-ai-sdk/docs/manual/generators/) lists every generator and its settings.

## OpenAI package

```python
from openai import OpenAI

client = OpenAI(base_url="https://inference.gateway.test/v1", api_key="<virtual key>")
```

## Anthropic package

```python
from anthropic import Anthropic

client = Anthropic(base_url="https://inference.gateway.test", api_key="<virtual key>")
```

The Anthropic base URL has no `/v1`. The package adds it.

## curl

```sh
curl https://inference.gateway.test/v1/chat/completions \
  -H "Authorization: Bearer <virtual key>" \
  -H "Content-Type: application/json" \
  -d '{"model": "your-model", "messages": [{"role": "user", "content": "Hello"}]}'
```

## How the gateway reads a call

The gateway takes the virtual key from `Authorization: Bearer <key>` or from `x-api-key`. The route of the call decides the API style. Each route belongs to one style, except `GET /v1/models`: with an `anthropic-version` header it is an Anthropic-compatible call, without it an OpenAI-compatible call. The gateway serves these routes and answers 404 to anything else:

| API style            | Routes                                                                                                                                                                                                                                                                                            |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| OpenAI-compatible    | `POST /v1/chat/completions`, `POST /v1/completions`, `POST /v1/responses`, `POST /v1/embeddings`, `POST /v1/images/generations`, `POST /v1/images/edits`, `POST /v1/images/variations`, `POST /v1/audio/transcriptions`, `POST /v1/audio/translations`, `POST /v1/audio/speech`, `GET /v1/models` |
| Anthropic-compatible | `POST /v1/messages`, `POST /v1/messages/count_tokens`, `GET /v1/models`                                                                                                                                                                                                                           |
| Ollama               | `POST /api/chat`, `POST /api/generate`, `POST /api/embed`, `POST /api/embeddings`, `POST /api/show`, `GET /api/tags`                                                                                                                                                                              |

Model aliases and parameters apply to JSON bodies. Image edits and variations, and audio transcriptions and translations, are file uploads, so they pass through as sent and need the provider's own model name.

The project's active provider needs an endpoint for the API style the app uses. If it has none, the gateway answers 404 and names the provider and the missing style.

`GET /healthz` answers `ok` without a key, for health checks.

## Errors from the gateway

The provider's own errors pass through unchanged. The gateway adds these:

| Status | When                                                                                                                                  |
| ------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| 400    | The path holds a `.` or `..` segment, a backslash, or an encoded dot, slash or backslash.                                             |
| 401    | The virtual key is missing, wrong or replaced, the project is disabled, or the project's provider key cannot be decrypted.            |
| 404    | The route is not served, or the active provider has no endpoint for the API style.                                                    |
| 408    | The request body arrived slower than `GATEWAY_READ_TIMEOUT_SECONDS`.                                                                  |
| 413    | The request body is larger than `GATEWAY_MAX_BODY_BYTES`.                                                                             |
| 415    | The request body is compressed.                                                                                                       |
| 429    | The project reached a limit. The body names the limit, and `Retry-After` says when to try again.                                      |
| 502    | The provider could not be reached.                                                                                                    |
| 504    | The provider was silent for longer than `GATEWAY_READ_TIMEOUT_SECONDS`, or the call took longer than `GATEWAY_TOTAL_TIMEOUT_SECONDS`. |

These statuses apply before the reply starts. Once the provider's reply is streaming, its status has gone to the app. A timeout or a provider error after that point ends the stream early.
