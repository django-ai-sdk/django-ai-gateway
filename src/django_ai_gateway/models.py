from __future__ import annotations

import json
import secrets
from datetime import UTC, date
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections, models
from django.utils import timezone

from django_ai_gateway.fields import EncryptedField
from django_ai_gateway.utils import hash_token

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import ManyRelatedManager, RelatedManager

VIRTUAL_KEY_PREFIX_LENGTH = 8


PROTECTED_PARAMETERS = frozenset({"model", "stream"})
MAX_PARAMETERS_BYTES = 8192


def validate_parameters(value: object) -> None:
    if not isinstance(value, dict):
        raise ValidationError('Use a JSON object, for example {"temperature": 0.2}.')
    protected = sorted(PROTECTED_PARAMETERS & value.keys())
    if protected:
        raise ValidationError(
            "The gateway sets %(fields)s itself.", params={"fields": ", ".join(protected)}
        )
    if len(json.dumps(value)) > MAX_PARAMETERS_BYTES:
        raise ValidationError("Keep parameters under 8 KB.")


def validate_provider_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and parts.hostname in settings.GATEWAY_PLAIN_HTTP_HOSTS:
        return
    raise ValidationError(
        "Use https. Plain http is only allowed for %(hosts)s.",
        params={"hosts": ", ".join(settings.GATEWAY_PLAIN_HTTP_HOSTS)},
    )


class ApiStyle(models.TextChoices):
    OPENAI = "OPENAI", "OpenAI-compatible"
    ANTHROPIC = "ANTHROPIC", "Anthropic-compatible"
    OLLAMA = "OLLAMA", "Ollama"


class AuthScheme(models.TextChoices):
    BEARER = "BEARER", "Authorization: Bearer"
    X_API_KEY = "X_API_KEY", "x-api-key"


class Provider(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=200)
    updated_at = models.DateTimeField(auto_now=True)

    if TYPE_CHECKING:
        endpoints: RelatedManager[Endpoint]
        aliases: RelatedManager[Alias]
        project_providers: RelatedManager[ProjectProvider]
        projects: ManyRelatedManager[Project, ProjectProvider]

    class Meta:
        ordering = ["slug"]

    def __str__(self) -> str:
        return self.name

    def get_delete_blockers(self) -> list[str]:
        return [f"Connected to {project.name}." for project in self.projects.order_by("slug")]


class Endpoint(models.Model):
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="endpoints")
    api_style = models.CharField(max_length=16, choices=ApiStyle.choices)
    base_url = models.URLField(
        validators=[validate_provider_url],
        help_text="Exactly as the provider documents it, e.g. https://openrouter.ai/api/v1. "
        "Plain http only for the hosts in GATEWAY_PLAIN_HTTP_HOSTS.",
    )
    auth_scheme = models.CharField(
        max_length=16, choices=AuthScheme.choices, default=AuthScheme.BEARER
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "api_style"], name="unique_endpoint_per_api_style"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider.slug} {self.get_api_style_display()}"


class Alias(models.Model):
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="aliases")
    name = models.CharField(max_length=200, help_text='What apps send, e.g. "pony-xs".')
    provider_model = models.CharField(
        max_length=200, help_text='What this provider gets, e.g. "openai/gpt-oss-120b:nitro".'
    )
    parameters = models.JSONField(
        default=dict,
        blank=True,
        validators=[validate_parameters],
        help_text="Fields added to every call to this model. Set null to remove a field.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    if TYPE_CHECKING:
        project_parameters: RelatedManager[ProjectParameters]

    class Meta:
        verbose_name_plural = "aliases"
        constraints = [
            models.UniqueConstraint(fields=["provider", "name"], name="unique_alias_per_provider"),
        ]

    def __str__(self) -> str:
        return f"{self.name} @ {self.provider.slug}"


class ProjectStatus(models.TextChoices):
    READY = "READY", "Ready"
    NEEDS_PROVIDER = "NEEDS_PROVIDER", "Needs a provider"
    NEEDS_KEY = "NEEDS_KEY", "Needs a key"
    DISABLED = "DISABLED", "Disabled"


class Project(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=200)
    providers = models.ManyToManyField(Provider, through="ProjectProvider", related_name="projects")
    provider = models.ForeignKey(
        Provider,
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
        help_text="The active provider. Must be one of the connected providers. Changing it is the swap.",
    )
    virtual_key_prefix = models.CharField(
        max_length=VIRTUAL_KEY_PREFIX_LENGTH, unique=True, null=True, editable=False
    )
    virtual_key_hash = models.CharField(max_length=64, unique=True, null=True, editable=False)
    disabled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Any value disables the project: new calls get 401 within a second. "
        "Streams already open run to their end.",
    )
    max_tokens_per_month = models.PositiveBigIntegerField(null=True, blank=True)
    max_tokens_per_day = models.PositiveBigIntegerField(null=True, blank=True)
    max_requests_per_minute = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=600,
        help_text="New projects start at 600; empty means no limit.",
    )
    max_open_streams = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=20,
        help_text="New projects start at 20; empty means no limit.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    if TYPE_CHECKING:
        project_providers: RelatedManager[ProjectProvider]
        model_parameters: RelatedManager[ProjectParameters]
        usage: RelatedManager[Usage]
        daily_usage: RelatedManager[DailyUsage]

    class Meta:
        ordering = ["slug"]

    def __str__(self) -> str:
        return self.name

    def issue_virtual_key(self) -> str:
        prefix = secrets.token_hex(VIRTUAL_KEY_PREFIX_LENGTH // 2)
        token = f"vk_{prefix}_{secrets.token_urlsafe(32)}"
        self.virtual_key_prefix = prefix
        self.virtual_key_hash = hash_token(token)
        self.save(update_fields=["virtual_key_prefix", "virtual_key_hash", "updated_at"])
        return token

    def disable(self) -> None:
        self.disabled_at = timezone.now()
        self.save(update_fields=["disabled_at", "updated_at"])

    def get_status(self) -> ProjectStatus:
        if self.disabled_at is not None:
            return ProjectStatus.DISABLED
        if self.provider_id is None:
            return ProjectStatus.NEEDS_PROVIDER
        if not self.virtual_key_prefix:
            return ProjectStatus.NEEDS_KEY
        return ProjectStatus.READY

    def get_setup_steps(self) -> dict[str, bool]:
        return {
            "provider": self.provider_id is not None,
            "key": bool(self.virtual_key_prefix),
            "first_call": self.usage.exists(),
        }

    def enable(self) -> None:
        self.disabled_at = None
        self.save(update_fields=["disabled_at", "updated_at"])

    def get_delete_blockers(self) -> list[str]:
        if not self.usage.exists():
            return []
        return ["It has call history. Disable it instead to keep that history."]


class ProjectProvider(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="project_providers")
    provider = models.ForeignKey(
        Provider, on_delete=models.PROTECT, related_name="project_providers"
    )
    api_key = EncryptedField(
        blank=True, help_text="Encrypted at rest. Leave empty for a provider without keys."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "provider"], name="unique_project_provider"),
        ]

    def get_key_state(self) -> str:
        if self.api_key is None:
            return "unreadable"
        return "saved" if self.api_key else "none"

    def __str__(self) -> str:
        return f"{self.project.slug} @ {self.provider.slug}"


class ProjectParameters(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="model_parameters")
    alias = models.ForeignKey(Alias, on_delete=models.CASCADE, related_name="project_parameters")
    parameters = models.JSONField(default=dict, blank=True, validators=[validate_parameters])
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "project parameters"
        constraints = [
            models.UniqueConstraint(fields=["project", "alias"], name="unique_project_parameters"),
        ]

    def __str__(self) -> str:
        return f"{self.project.slug} {self.alias}"


class Usage(models.Model):
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="usage")
    provider = models.CharField(
        max_length=50, help_text="A copy of the provider slug, so history survives renames."
    )
    model = models.CharField(max_length=200, help_text="What the app sent.")
    provider_model = models.CharField(max_length=200, help_text="What the provider got.")
    input_tokens = models.PositiveIntegerField(null=True)
    output_tokens = models.PositiveIntegerField(null=True)
    status_code = models.PositiveSmallIntegerField()
    duration_ms = models.PositiveIntegerField()
    started_at = models.DateTimeField()

    class Meta:
        verbose_name_plural = "usage"
        indexes = [
            models.Index(fields=["project", "started_at"], name="usage_project_started"),
            models.Index(fields=["started_at"], name="usage_started"),
            models.Index(fields=["provider", "started_at"], name="usage_provider_started"),
            models.Index(
                fields=["started_at"],
                condition=models.Q(status_code__gte=400),
                name="usage_failed_started",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.project_id} {self.model} {self.started_at:%Y-%m-%d %H:%M}"


DAILY_COUNTERS = ("calls", "failed", "input_tokens", "output_tokens")


class DailyUsageManager(models.Manager["DailyUsage"]):
    def add_calls(self, calls: list[Usage]) -> None:
        totals: dict[tuple[date, int, str, str], list[int]] = {}
        for call in calls:
            key = (
                call.started_at.astimezone(UTC).date(),
                call.project_id,
                call.provider,
                call.model,
            )
            counts = totals.setdefault(key, [0, 0, 0, 0])
            counts[0] += 1
            counts[1] += call.status_code >= 400
            counts[2] += call.input_tokens or 0
            counts[3] += call.output_tokens or 0
        table = self.model._meta.db_table
        # The ORM's upsert can only overwrite a column; adding to it takes plain SQL.
        sql = (
            f"INSERT INTO {table} (day, project_id, provider, model, {', '.join(DAILY_COUNTERS)}) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (day, project_id, provider, model) DO UPDATE SET "
            + ", ".join(f"{name} = {table}.{name} + EXCLUDED.{name}" for name in DAILY_COUNTERS)
        )
        with connections[self.db].cursor() as cursor:
            cursor.executemany(sql, [(*key, *counts) for key, counts in totals.items()])


class DailyUsage(models.Model):
    day = models.DateField()
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="daily_usage")
    provider = models.CharField(max_length=50)
    model = models.CharField(max_length=200)
    calls = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    input_tokens = models.PositiveBigIntegerField(default=0)
    output_tokens = models.PositiveBigIntegerField(default=0)

    objects = DailyUsageManager()

    class Meta:
        verbose_name_plural = "daily usage"
        constraints = [
            models.UniqueConstraint(
                fields=["day", "project", "provider", "model"], name="unique_daily_usage"
            ),
        ]
        indexes = [models.Index(fields=["project", "day"], name="daily_usage_project_day")]

    def __str__(self) -> str:
        return f"{self.project_id} {self.model} {self.day}"


class AuditSource(models.TextChoices):
    DASHBOARD = "DASHBOARD", "Dashboard"
    SIGN_IN = "SIGN_IN", "Sign-in"
    COMMAND = "COMMAND", "Command line"


class AuditEvent(models.Model):
    created_at = models.DateTimeField(default=timezone.now)
    # ty reads settings.AUTH_USER_MODEL as untyped and picks django-stubs' deprecated overload
    actor = models.ForeignKey(  # ty: ignore[deprecated]
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    actor_name = models.CharField(
        max_length=150, blank=True, help_text="Kept when the user is deleted."
    )
    source = models.CharField(max_length=16, choices=AuditSource.choices)
    action = models.CharField(max_length=50)
    target_type = models.CharField(max_length=50, blank=True)
    target_id = models.PositiveBigIntegerField(null=True, blank=True)
    target_name = models.CharField(max_length=200, blank=True)
    changes = models.JSONField(default=dict, blank=True, help_text="Field: [before, after].")
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["-created_at"], name="audit_created"),
            models.Index(fields=["target_type", "target_id"], name="audit_target"),
        ]

    def __str__(self) -> str:
        return f"{self.actor_name} {self.action} {self.target_name}".strip()
