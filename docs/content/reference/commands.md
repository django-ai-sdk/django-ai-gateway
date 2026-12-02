---
title: Commands
sidebar:
  order: 2
---

The gateway adds three management commands. Run them with `python manage.py <command>`, or `uv run python demo/manage.py <command>` in a checkout.

## The proxy

The package installs a `gateway` command that runs the proxy. Like any Django tool, it reads `DJANGO_SETTINGS_MODULE`, and it finds that module from the directory it runs in. In a checkout, `just serve` runs it with `demo.settings`. The dashboard runs separately, with uvicorn.

```sh
DJANGO_SETTINGS_MODULE=yourproject.settings gateway [--host HOST] [--port PORT] [--tls-cert FILE --tls-key FILE]
```

The options default to `GATEWAY_HOST`, `GATEWAY_PORT`, `GATEWAY_TLS_CERT` and `GATEWAY_TLS_KEY`, and otherwise to `127.0.0.1`, port 8080 and plain http. See [Settings](settings.md#the-proxy).

## issue_virtual_key

Issues a new virtual key for a project and prints it once. The new key replaces the old one.

```sh
python manage.py issue_virtual_key <project slug>
```

The dashboard does the same from the project page.

## rotate_keys

Re-encrypts every stored provider key with the newest key in `GATEWAY_FERNET_KEYS`. It refuses to run, and changes nothing, while any stored key cannot be decrypted. See [Rotating the Fernet key](../operations/security.md#rotating-the-fernet-key) for the order of steps.

```sh
python manage.py rotate_keys
```

## report_usage

Prints calls, input tokens and output tokens, grouped by project, model or provider.

```sh
python manage.py report_usage [--project SLUG] [--since YYYY-MM-DD] [--by project|model|provider]
```

| Option      | Default       | What                                               |
| ----------- | ------------- | -------------------------------------------------- |
| `--project` | every project | Only this project.                                 |
| `--since`   | all time      | Only calls that started on or after this day, UTC. |
| `--by`      | `project`     | What to group by.                                  |

## From other packages

The dashboard's users are Django users, and its lockouts come from django-axes:

- `createsuperuser` and `changepassword` manage users.
- `axes_reset` lifts every lockout.
