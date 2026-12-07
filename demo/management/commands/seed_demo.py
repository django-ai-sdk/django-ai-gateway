from __future__ import annotations

import math
import random
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone
from django_ai_gateway.audit import record_command
from django_ai_gateway.models import (
    Alias,
    ApiStyle,
    AuditEvent,
    AuthScheme,
    DailyUsage,
    Endpoint,
    Project,
    ProjectParameters,
    ProjectProvider,
    Provider,
    Usage,
)

DAYS = 30
STATUS_WEIGHTS = {200: 984, 429: 7, 502: 4, 400: 2, 504: 2, 401: 1}
NIGHTLY_WEIGHTS = [1 if hour in (2, 3) else 0 for hour in range(24)]
HOURLY_WEIGHTS = [1, 1, 1, 1, 1, 2, 3, 5, 8, 10, 10, 9, 8, 9, 10, 10, 9, 7, 5, 4, 3, 2, 2, 1]


@dataclass(frozen=True)
class ProviderSeed:
    slug: str
    name: str
    api_style: str
    base_url: str
    auth_scheme: str
    aliases: dict[str, str]
    seconds: float


@dataclass(frozen=True)
class ProjectSeed:
    slug: str
    name: str
    providers: tuple[str, ...]
    calls_per_day: int
    models: dict[str, int]
    input_tokens: int
    output_tokens: int
    disabled: bool = False
    switched_days_ago: int = 0


PROVIDERS = (
    ProviderSeed(
        "sovereign",
        "SovereignProvider",
        ApiStyle.OPENAI,
        "https://api.sovereign.example/v1",
        AuthScheme.BEARER,
        {
            "sure-xs": "meta-llama/Llama-3.1-8B-Instruct",
            "sure-m": "meta-llama/Llama-3.3-70B-Instruct",
            "sure-l": "deepseek-ai/DeepSeek-R1",
            "sure-vision": "Qwen/Qwen2.5-VL-72B-Instruct",
            "sure-embed": "BAAI/bge-m3",
        },
        3.2,
    ),
    ProviderSeed(
        "openai",
        "OpenAI",
        ApiStyle.OPENAI,
        "https://api.openai.com/v1",
        AuthScheme.BEARER,
        {"sure-xs": "gpt-oss-20b", "sure-m": "gpt-oss-120b"},
        2.4,
    ),
    ProviderSeed(
        "closedrouter",
        "ClosedRouter",
        ApiStyle.OPENAI,
        "https://closedrouter.example/api/v1",
        AuthScheme.BEARER,
        {
            "sure-xs": "qwen/qwen3-32b",
            "sure-m": "mistralai/mistral-small-3.2-24b-instruct",
            "sure-l": "moonshotai/kimi-k2",
            "sure-vision": "meta-llama/llama-4-maverick",
        },
        2.8,
    ),
    ProviderSeed(
        "ollama",
        "Ollama on the build server",
        ApiStyle.OLLAMA,
        "http://localhost:11434",
        AuthScheme.BEARER,
        {"sure-xs": "llama3.2:3b", "sure-m": "qwen3:14b", "sure-vision": "llama3.2-vision:11b"},
        6.5,
    ),
)

PROJECTS = (
    ProjectSeed(
        "molenwijk-transport",
        "Molenwijk Transport",
        ("sovereign", "openai"),
        900,
        {"sure-m": 6, "sure-xs": 3, "sure-vision": 1},
        2400,
        380,
        switched_days_ago=4,
    ),
    ProjectSeed(
        "zorggroep-duinzicht",
        "Zorggroep Duinzicht",
        ("sovereign",),
        700,
        {"sure-embed": 6, "sure-xs": 4},
        900,
        120,
    ),
    ProjectSeed(
        "grachtbank",
        "Grachtbank",
        ("closedrouter", "ollama"),
        260,
        {"sure-m": 5, "sure-xs": 4, "sure-vision": 1},
        1200,
        450,
    ),
    ProjectSeed(
        "polderpers",
        "Polderpers",
        ("ollama",),
        40,
        {"sure-m": 1},
        5200,
        1400,
    ),
    ProjectSeed(
        "tulpenhuis",
        "Tulpenhuis",
        ("openai",),
        120,
        {"sure-xs": 1},
        600,
        200,
        disabled=True,
    ),
)
ALIAS_PARAMETERS = {
    ("sovereign", "sure-l"): {"temperature": 0.6, "max_tokens": 8192},
    ("openai", "sure-m"): {"reasoning_effort": "medium"},
    ("closedrouter", "sure-l"): {"reasoning": {"effort": "medium"}},
    ("ollama", "sure-m"): {"think": False},
}
PROJECT_PARAMETERS = {
    ("grachtbank", "closedrouter", "sure-l"): {"reasoning": {"effort": "low", "exclude": True}},
    ("molenwijk-transport", "sovereign", "sure-xs"): {"temperature": 0.1},
}
HISTORY = (
    (
        9,
        "anne",
        "DASHBOARD",
        "limits",
        "zorggroep-duinzicht",
        {},
    ),
    (6, "anne", "DASHBOARD", "disable", "tulpenhuis", {"disabled": [False, True]}),
    (
        4,
        "pieter",
        "DASHBOARD",
        "activate",
        "molenwijk-transport",
        {"active provider": ["OpenAI", "SovereignProvider"]},
    ),
    (
        2,
        "pieter",
        "DASHBOARD",
        "parameters",
        "grachtbank",
        {"sure-l at ClosedRouter": [None, {"reasoning": {"effort": "low", "exclude": True}}]},
    ),
    (1, "jan", "SIGN_IN", "login_failed", "", {}),
    (
        0,
        "anne",
        "DASHBOARD",
        "issue_virtual_key",
        "fietslab",
        {"virtual key": [None, "vk_3f9a21c0_…"]},
    ),
)
NEW_CUSTOMER = ("fietslab", "Fietslab")
BUSIEST = "molenwijk-transport"
NEAR_MONTHLY_LIMIT = "zorggroep-duinzicht"
NIGHTLY = "polderpers"


class Command(BaseCommand):
    help = "Fill an empty database with demo providers, projects and 30 days of calls."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--reset", action="store_true", help="Delete all gateway data first.")
        parser.add_argument("--seed", type=int, default=7, help="Random seed, for repeatable data.")

    def handle(self, *args: Any, **options: Any) -> None:
        if Provider.objects.exists() or Project.objects.exists():
            if not options["reset"]:
                raise CommandError(
                    "The database already has gateway data. Use --reset to replace it."
                )
        random_source = random.Random(options["seed"])
        with transaction.atomic():
            if options["reset"]:
                delete_gateway_data()
            providers = create_providers()
            keys = create_projects(providers, random_source)
        for slug, token in keys.items():
            self.stdout.write(f"{slug}: {token}")
        calls = Usage.objects.count()
        record_command(
            "seed_demo",
            changes={"reset": [None, options["reset"]], "calls": [None, calls]},
        )
        self.stdout.write(self.style.SUCCESS(f"Seeded {calls} calls."))


def delete_gateway_data() -> None:
    for model in (
        DailyUsage,
        Usage,
        ProjectParameters,
        ProjectProvider,
        Project,
        Alias,
        Endpoint,
        Provider,
    ):
        model.objects.all().delete()


def create_providers() -> dict[str, tuple[Provider, ProviderSeed]]:
    providers = {}
    for seed in PROVIDERS:
        provider = Provider.objects.create(slug=seed.slug, name=seed.name)
        Endpoint.objects.create(
            provider=provider,
            api_style=seed.api_style,
            base_url=seed.base_url,
            auth_scheme=seed.auth_scheme,
        )
        Alias.objects.bulk_create(
            Alias(
                provider=provider,
                name=name,
                provider_model=model,
                parameters=ALIAS_PARAMETERS.get((seed.slug, name), {}),
            )
            for name, model in seed.aliases.items()
        )
        providers[seed.slug] = (provider, seed)
    return providers


def create_projects(
    providers: dict[str, tuple[Provider, ProviderSeed]], random_source: random.Random
) -> dict[str, str]:
    now = timezone.now()
    keys = {}
    for seed in PROJECTS:
        project = Project.objects.create(slug=seed.slug, name=seed.name)
        for slug in seed.providers:
            provider = providers[slug][0]
            api_key = "" if slug == "ollama" else f"sk-demo-{secrets.token_hex(16)}"
            ProjectProvider.objects.create(project=project, provider=provider, api_key=api_key)
        active, active_seed = providers[seed.providers[0]]
        project.provider = active
        project.save(update_fields=["provider", "updated_at"])
        keys[seed.slug] = project.issue_virtual_key()
        previous_seed = providers[seed.providers[-1]][1]
        calls = generate_calls(project, seed, active_seed, previous_seed, now, random_source)
        Usage.objects.bulk_create(calls, batch_size=2000)
        DailyUsage.objects.add_calls(calls)
        if seed.disabled:
            project.disable()
    set_limits(now)
    for (project_slug, provider_slug, alias_name), parameters in PROJECT_PARAMETERS.items():
        ProjectParameters.objects.create(
            project=Project.objects.get(slug=project_slug),
            alias=Alias.objects.get(provider__slug=provider_slug, name=alias_name),
            parameters=parameters,
        )
    new_slug, new_name = NEW_CUSTOMER
    Project.objects.create(slug=new_slug, name=new_name)
    create_history(now)
    return keys


def create_history(now: datetime) -> None:
    for days_ago, actor, source, action, slug, changes in HISTORY:
        project = Project.objects.get(slug=slug) if slug else None
        if action == "limits" and project is not None:
            changes = {"tokens a month": [None, project.max_tokens_per_month]}
        AuditEvent.objects.create(
            created_at=now - timedelta(days=days_ago, hours=3, minutes=days_ago * 7),
            actor_name=actor,
            source=source,
            action=action,
            target_type="project" if project else "",
            target_id=project.pk if project else None,
            target_name=project.name if project else "",
            changes=changes,
            ip_address="192.0.2.10",
        )


def generate_calls(
    project: Project,
    seed: ProjectSeed,
    active: ProviderSeed,
    previous: ProviderSeed,
    now: datetime,
    random_source: random.Random,
) -> list[Usage]:
    calls = []
    models = list(seed.models)
    model_weights = list(seed.models.values())
    statuses = list(STATUS_WEIGHTS)
    status_weights = list(STATUS_WEIGHTS.values())
    last_day = 6 if seed.disabled else 0
    hours = NIGHTLY_WEIGHTS if seed.slug == NIGHTLY else HOURLY_WEIGHTS
    for days_ago in range(DAYS, last_day - 1, -1):
        day = (now - timedelta(days=days_ago)).replace(hour=0, minute=0, second=0, microsecond=0)
        weekend = day.weekday() >= 5
        growth = 0.7 + 0.3 * (DAYS - days_ago) / DAYS
        count = int(seed.calls_per_day * growth * (0.45 if weekend else 1.0))
        count = max(1, int(random_source.gauss(count, count * 0.08)))
        provider = previous if days_ago > seed.switched_days_ago > 0 else active
        for _ in range(count):
            started_at = day + timedelta(
                hours=random_source.choices(range(24), hours)[0],
                seconds=random_source.uniform(0, 3600),
            )
            if started_at > now:
                continue
            model = random_source.choices(models, model_weights)[0]
            if model not in provider.aliases:
                model = "sure-m"
            status = random_source.choices(statuses, status_weights)[0]
            calls.append(
                make_call(project, seed, provider, model, status, started_at, random_source)
            )
    return calls


def make_call(
    project: Project,
    seed: ProjectSeed,
    provider: ProviderSeed,
    model: str,
    status: int,
    started_at: datetime,
    random_source: random.Random,
) -> Usage:
    embedding = model == "sure-embed"
    if status in (401, 429):
        duration = random_source.uniform(2, 15)
        input_tokens = output_tokens = None
    else:
        seconds = 0.18 if embedding else provider.seconds
        duration = random_source.lognormvariate(math.log(seconds * 1000), 0.45)
        if status == 504:
            duration = 300_000 + random_source.uniform(0, 2000)
        input_tokens = int(random_source.lognormvariate(math.log(seed.input_tokens), 0.5))
        output_tokens = (
            None
            if embedding
            else int(random_source.lognormvariate(math.log(seed.output_tokens), 0.6))
        )
        if status >= 400:
            input_tokens = output_tokens = None
    return Usage(
        project=project,
        provider=provider.slug,
        model=model,
        provider_model=provider.aliases.get(model, model),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        status_code=status,
        duration_ms=int(duration),
        started_at=started_at.astimezone(UTC),
    )


def set_limits(now: datetime) -> None:
    today = now.date()
    month_start = today.replace(day=1)
    support = Project.objects.get(slug=BUSIEST)
    support.max_tokens_per_day = round_up(get_tokens(support, today, today) / 0.62)
    support.max_tokens_per_month = round_up(get_tokens(support, month_start, today) / 0.45)
    support.max_requests_per_minute = 300
    support.save()
    docs = Project.objects.get(slug=NEAR_MONTHLY_LIMIT)
    docs.max_tokens_per_month = round_up(get_tokens(docs, month_start, today) / 0.88)
    docs.save()


def get_tokens(project: Project, first_day: Any, last_day: Any) -> int:
    rows = DailyUsage.objects.filter(project=project, day__gte=first_day, day__lte=last_day)
    return sum(row.input_tokens + row.output_tokens for row in rows)


def round_up(value: float) -> int:
    step = 10 ** max(0, len(str(int(value))) - 2)
    return max(step, math.ceil(value / step) * step)
