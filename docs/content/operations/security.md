---
title: Security
sidebar:
  order: 2
---

The gateway holds every project's provider keys, so it is worth more to an attacker than any one app. This page lists what protects the keys, the dashboard and the calls.

## Virtual keys

A virtual key looks like `vk_<prefix>_<random>`. The prefix is 8 hex characters that identify the key in the dashboard. The random part comes from Python's `secrets` module. The database stores the prefix and a SHA-256 hash of the whole key, never the key itself, so the dashboard shows a new key once.

A project has one virtual key at a time. Issuing a new key replaces the old one, and the old key gets 401 within a second. Disabling the project stops its key the same way.

## Provider keys

Provider keys are encrypted with Fernet before they reach the database. `GATEWAY_FERNET_KEYS` holds the Fernet keys, newest first. The newest key encrypts, and every key in the list can decrypt. When the list is empty or holds an invalid key, Django's system checks fail with `django_ai_gateway.E001`, so `migrate`, `gateway` and the management commands stop before they start.

The dashboard never shows a provider key after it is saved. You can only replace it. When a stored key cannot be decrypted, the gateway logs an error and that project's calls get 401 until you fix the key list or replace the key.

### Rotating the Fernet key

1. Put the new key first in `GATEWAY_FERNET_KEYS` for both the proxy and the dashboard, and restart them.
2. Run `python manage.py rotate_keys`. It re-encrypts every provider key with the new key. It refuses to run, and changes nothing, while any stored key cannot be decrypted.
3. Remove the old key from `GATEWAY_FERNET_KEYS` and restart again.

## What the proxy forwards

The proxy removes the virtual key before the call leaves. It drops the `Authorization`, `x-api-key`, `x-goog-api-key` and `api-key` headers and a `key` query parameter, and adds the provider key in the endpoint's auth scheme. It also drops:

- cookies, `Host`, `Forwarded` and the `X-Forwarded-*` and `X-Real-IP` headers;
- `OpenAI-Organization` and `OpenAI-Project`, which name the app's own OpenAI account;
- hop-by-hop headers and any header starting with `proxy-`.

It asks the provider for an uncompressed reply, refuses compressed request bodies with 415, and does not follow redirects. From the reply it drops `Set-Cookie`, `Location`, `Alt-Svc` and the organization headers of OpenAI and Anthropic.

The proxy refuses paths with `.` or `..` segments, backslashes, or encoded dots, slashes or backslashes, so a call cannot reach another path on the provider. It serves only the routes listed on [Point apps at the gateway](../getting-started/connect-apps.md#how-the-gateway-reads-a-call).

Endpoint base URLs must use https, except for the hosts in `GATEWAY_PLAIN_HTTP_HOSTS`.

## What the gateway stores and logs

The gateway does not store request or reply bodies. For each call it stores the project, the provider, both model names, the token counts, the status code, the duration and the start time.

The proxy turns off aiohttp's access log, because a query string can hold a `?key=` token. Instead, the `gateway.calls` logger writes one line per call: the project slug, the method, the first 200 characters of the path, the API style, the provider, the status and the duration.

### Audit log

The gateway stores an audit event for every change and every sign-in. Superusers, and users with the "view audit event" permission, see them on the **Audit log** page. Each event has the time, who, where it came from, the action, the project or provider, the fields before and after, and the IP address.

- **Dashboard:** creating, renaming, disabling, enabling and deleting a project; changing its limits and model parameters; adding and removing a provider, replacing a provider key and switching the active provider; issuing a virtual key; creating, changing and deleting a provider.
- **Sign-in:** signing in and out, failed sign-ins with the username only, and, in `demo/`, lockouts and passkeys or authenticator apps added or removed.
- **Command line:** `issue_virtual_key`, `rotate_keys` and `seed_demo`, with the operating system user.

Provider keys and virtual keys never reach the audit log: a replaced key shows as "replaced", a virtual key by its prefix only. The `gateway.audit` logger also writes one line per event.

![The Audit log page: who changed what, and when](../screenshots/audit.png)

## The dashboard

### Who can use it

Only active staff users can sign in. What they see and change follows Django's model permissions on the gateway models, such as `gateway.view_project` and `gateway.change_project`. Only superusers can add, change or delete providers.

The dashboard has no signup, password reset or password change page. Manage users on the command line:

- `manage.py createsuperuser` creates a superuser.
- `manage.py changepassword <user>` sets a password.
- `manage.py shell` creates staff users and gives them permissions.

Passwords need 12 characters or more and must pass Django's other password validators.

### Signing in

Sign-in uses [django-allauth](https://docs.allauth.org/): its account and MFA apps, with username sign-in, no social providers and no email flows.

1. Open `/login/` and sign in with your username and password, or with **Sign in with a passkey** once you have one. Inactive and non-staff accounts are refused, also by passkey.
2. Staff need a second factor. Until the account has a passkey or an authenticator app, every dashboard page sends you to **Passkeys and 2FA** at `/mfa/`, which is also in the sidebar. `GATEWAY_REQUIRE_MFA=false` turns this off.
3. To add a passkey, choose **Add a passkey**, confirm your password, keep **Passkey** ticked, and follow the browser: Touch ID, Windows Hello, a phone or a security key. The first factor also creates ten recovery codes. Save them. An authenticator app (TOTP) works as well.
4. Next time, **Sign in with a passkey** signs you in directly. A password sign-in asks for the passkey or an app code as the second step. Each recovery code works once.

A passkey belongs to a host name. One made on `https://admin.gateway.test` works only there, and one made on `http://localhost:8000` works only there. Use `localhost`, not `127.0.0.1`, because browsers allow passkeys over plain http only on `localhost`. Set `GATEWAY_WEBAUTHN_RP_ID` to pin passkeys to one host name.

Changing passkeys asks for the password again.

### Lockouts and sessions

- Five failed passwords lock that username and IP address for an hour. This is django-axes. `manage.py axes_reset` lifts every lock.
- allauth limits failed logins to 10 a minute per IP address and 5 per 5 minutes per username. It also limits passkey attempts per IP address.
- A session ends when the browser closes, and after 8 hours at most.
- On Django 6.0 and newer, the dashboard sends a Content Security Policy that blocks framing, plugins and forms posting to other sites.

### Lost every factor

A superuser removes a user's factors in `manage.py shell`:

```python
from allauth.mfa.models import Authenticator

Authenticator.objects.filter(user__username="<user>").delete()
```

The user then signs in with the password and adds a new factor.

## Containers

The Docker image runs as a user without root rights. `compose.yaml` runs the containers with a read-only file system, all Linux capabilities dropped and `no-new-privileges`, and publishes their ports on 127.0.0.1 only.
