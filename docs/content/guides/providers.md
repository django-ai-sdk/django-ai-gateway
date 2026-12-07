---
title: Providers and switching
sidebar:
  order: 1
---

A provider is one API the gateway sends calls to. A project connects to one or more providers, each with the project's own key, and sends its calls to one of them: the active provider. Switching a project means making another connected provider active.

## Providers

Only a superuser can add, change or delete a provider. A provider has a name, a slug, endpoints and model aliases. Every project shares the provider's endpoints and aliases. The keys belong to the projects.

![A provider page: its endpoint, its model aliases and the projects that use it](../screenshots/provider.png)

### Endpoints

An endpoint is one API style that the provider speaks. A provider has at most one endpoint per style: OpenAI-compatible, Anthropic-compatible or Ollama. OpenRouter, for example, can have both an OpenAI-compatible endpoint and an Anthropic-compatible endpoint. A local Ollama speaks all three; add only the styles your apps use.

Each endpoint has a base URL and an auth scheme. Enter the base URL exactly as the provider documents it. The gateway adds the path of the call to it:

| API style            | The app calls          | The gateway calls              | Example base URL                                            |
| -------------------- | ---------------------- | ------------------------------ | ----------------------------------------------------------- |
| OpenAI-compatible    | `/v1/chat/completions` | base URL + `/chat/completions` | `https://api.openai.com/v1`, `https://openrouter.ai/api/v1` |
| Anthropic-compatible | `/v1/messages`         | base URL + `/v1/messages`      | `https://api.anthropic.com`                                 |
| Ollama               | `/api/chat`            | base URL + `/api/chat`         | `http://localhost:11434`                                    |

For the OpenAI-compatible style the gateway drops the app's `/v1`, because OpenAI-compatible providers put their version in the base URL. The query string goes along, except a `key` parameter.

The base URL must use https. Plain http works only for the hosts in `GATEWAY_PLAIN_HTTP_HOSTS`, which are `localhost`, `127.0.0.1` and `host.docker.internal` by default. From inside Docker, a local Ollama is at `http://host.docker.internal:11434`.

**Check** next to a saved endpoint asks it for its model list, as the first connected project with a key. It shows up once a project is connected to the provider. *Works* means the address, the API style and the key are right. The check uses the saved address, so save a changed address first.

The auth scheme says how the provider takes its key: `Authorization: Bearer <key>` or `x-api-key: <key>`. The Anthropic API uses `x-api-key`.

### Model aliases

An alias maps a model name that apps send to the name this provider uses. For example, `sure-xs` can map to `openai/gpt-oss-120b:nitro` on OpenRouter and to `gpt-oss:120b` on a local Ollama. An app that sends `sure-xs` then works on either provider without a change.

The gateway replaces the `model` field of the JSON body when the name has an alias on the active provider. Any other name goes to the provider unchanged. The usage record keeps both names: the one the app sent and the one the provider got.

### Model parameters

Model parameters are JSON fields the gateway adds to every call for a model, such as a reasoning setting or a temperature. They belong to the alias, because the right fields depend on the provider's model:

| Model behind the alias      | Turns reasoning down or off                            |
| --------------------------- | ------------------------------------------------------ |
| Qwen3 on vLLM               | `{"chat_template_kwargs": {"enable_thinking": false}}` |
| gpt-oss on vLLM or OpenAI   | `{"reasoning_effort": "low"}`                          |
| A router such as OpenRouter | `{"reasoning": {"effort": "low", "exclude": true}}`    |
| Ollama                      | `{"think": false}`                                     |

Set them in two places:

- On the provider page, next to each alias. They apply to every project.
- On a project's **Models** tab, for one alias of one of its providers. They apply to that project only and come after the provider's.

Each parameter is a row with a name, a type and a value. The name field suggests common parameters, such as `temperature` and `reasoning.effort`. A dot in a name sets a nested field: `chat_template_kwargs.enable_thinking` becomes `{"chat_template_kwargs": {"enable_thinking": …}}`. The type **Remove** sends `null`. The `{}` button shows the parameters as JSON, for editing them directly.

The gateway's value always wins over what the app sends. Nested objects merge, so `chat_template_kwargs` keeps the app's other fields. A field set to `null` is removed from the call. This is JSON Merge Patch (RFC 7386). `model` and `stream` cannot be set, because the gateway manages them. When a project switches provider, the parameters of the new provider's alias apply within a second.

![The Models tab of a project: each alias of its providers, the provider's parameters and the project's own](../screenshots/project-models.png)

## Projects and connections

A project connects to a provider with the project's own API key for that provider. The key is encrypted in the database, and the dashboard never shows it again. Leave it empty for a provider that needs no key, such as a local Ollama. A project can connect to several providers, and one of them is active.

The project page has five tabs: **Overview**, **Providers**, **Models**, **Limits** and **Settings**. Connections, their keys and the active provider are on **Providers**.

![The Providers tab of a project: two connected providers, one of them active](../screenshots/project-providers.png)

## Switching

To switch, make another connected provider active on the project page. The proxy checks the database for changes once a second, so new calls go to the new provider within a second. Streams that are already open finish on the old provider.

Before you switch, check that the new provider:

- has an endpoint for every API style the project's apps use. Otherwise those calls get 404.
- has aliases for the model names the apps send. Otherwise those names reach the new provider unchanged, and it is likely to reject them.

The dashboard helps with the second check. It looks at the model names the project sent in the last 7 days that have an alias on the active provider. For each other connected provider it lists the names that provider has no alias for, and it warns again when you confirm the switch.

You can switch back the same way at any time.

## Disabling a project

Disabling a project stops its calls: new calls get 401 within a second, and open streams run to their end. Enabling it again restores the same key. Issuing a new virtual key replaces the old one, which then gets 401 within a second.

A project with call history cannot be deleted. Disable it instead, which keeps the history. A provider that a project connects to cannot be deleted either.
