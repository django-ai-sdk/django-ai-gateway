from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import F, Q
from django.db.models.functions import TruncHour
from django.urls import reverse
from django.utils import timezone
from django.views.generic import TemplateView

from django_ai_gateway.models import DailyUsage, Project, Usage
from django_ai_gateway.views.base import (
    DashboardMixin,
    can_view,
    daily_summary,
    get_change,
    get_duration_percentile,
    has_model_perm,
    raw_summary,
    tokens_sum,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet


OVERVIEW_RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
CHART_SERIES = 5


def get_overview(now: datetime, range_key: str, *, with_projects: bool = True) -> dict[str, Any]:
    span = OVERVIEW_RANGES[range_key]
    hourly = range_key == "24h"
    this_hour = now.replace(minute=0, second=0, microsecond=0)
    if hourly:
        start = this_hour - timedelta(hours=23)
    else:
        start = this_hour.replace(hour=0) - timedelta(days=span.days - 1)
    calls_in_range = Usage.objects.filter(started_at__gte=start, started_at__lte=now)
    rows: QuerySet[Any]
    before: QuerySet[Any]
    if hourly:
        rows = calls_in_range
        before = Usage.objects.filter(started_at__gte=start - span, started_at__lt=start)
        summary = raw_summary
    else:
        rows = DailyUsage.objects.filter(day__gte=start.date(), day__lte=now.date())
        before = DailyUsage.objects.filter(day__gte=(start - span).date(), day__lt=start.date())
        summary = daily_summary
    bucket = TruncHour("started_at") if hourly else F("day")
    grouped = list(
        rows.annotate(bucket=bucket)
        .values("bucket", "project_id", "project__name", "provider")
        .annotate(**summary())
    )
    current = {name: sum(row[name] for row in grouped) for name in ("calls", "tokens", "failed")}
    previous = before.aggregate(**summary())
    for totals in (current, previous):
        calls = totals["calls"]
        totals["failed_percent"] = round(totals["failed"] * 100 / calls, 1) if calls else None
    if hourly:
        current["p95"] = get_duration_percentile(calls_in_range, current["calls"], 95)
    else:
        last_day = Usage.objects.filter(started_at__gte=now - timedelta(hours=24))
        current["p95"] = get_duration_percentile(last_day, last_day.count(), 95)
    previous["p95"] = None
    tiles = [
        {
            "label": "Calls",
            "value": current["calls"],
            "kind": "count",
            "change": get_change(current["calls"], previous["calls"]),
        },
        {
            "label": "Tokens",
            "value": current["tokens"],
            "kind": "count",
            "change": get_change(current["tokens"], previous["tokens"]),
        },
        {
            "label": "Failed",
            "value": current["failed_percent"],
            "kind": "percent",
            "change": get_change(current["failed_percent"], previous["failed_percent"]),
            "lower_is_better": True,
        },
        {
            "label": "95% answered within",
            "value": current["p95"],
            "kind": "duration",
            "change": None,
            "note": "Last 24 hours",
        },
    ]

    tokens_by_project: dict[tuple[int, str], int] = {}
    tokens_by_bucket: dict[Any, int] = {}
    calls_by_provider: dict[str, dict[str, int]] = {}
    for row in grouped:
        project_key = (row["project_id"], row["project__name"])
        tokens_by_project[project_key] = tokens_by_project.get(project_key, 0) + row["tokens"]
        tokens_by_bucket[row["bucket"]] = tokens_by_bucket.get(row["bucket"], 0) + row["tokens"]
        provider = calls_by_provider.setdefault(row["provider"], {"calls": 0, "failed": 0})
        provider["calls"] += row["calls"]
        provider["failed"] += row["failed"]
    by_project = sorted(tokens_by_project.items(), key=lambda item: -item[1])
    top = [(key, tokens) for key, tokens in by_project[:CHART_SERIES] if tokens]
    others = sum(tokens for _, tokens in by_project[CHART_SERIES:])
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    first = start if hourly else start.date()
    keys = [first + step * offset for offset in range(24 if hourly else span.days)]
    totals_by_key = {key: tokens_by_bucket.get(key, 0) for key in keys}
    peak = max(totals_by_key.values(), default=0) or 1
    total_tokens = current["tokens"] or 1
    legend: list[dict[str, Any]] = [
        {
            "name": name,
            "tokens": tokens,
            "share": tokens * 100 // total_tokens,
            "url": reverse("dashboard:project", args=[project_id]),
        }
        for (project_id, name), tokens in top
    ]
    if others:
        legend.append(
            {"name": "Others", "tokens": others, "share": others * 100 // total_tokens, "url": None}
        )
    chart = [
        {"key": key, "total": total, "percent": total * 100 / peak}
        for key, total in totals_by_key.items()
    ]

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    used = {
        row["project_id"]: row
        for row in DailyUsage.objects.filter(day__gte=month.date())
        .values("project_id")
        .annotate(day=tokens_sum(Q(day=today.date())), month=tokens_sum())
    }
    closest = []
    for project in Project.objects.filter(disabled_at__isnull=True).exclude(
        max_tokens_per_day__isnull=True, max_tokens_per_month__isnull=True
    ):
        spent = used.get(project.pk, {"day": 0, "month": 0})
        candidates = [
            {
                "project": project,
                "period": period,
                "percent": min(100, spent[period] * 100 // limit),
            }
            for period, limit in (
                ("day", project.max_tokens_per_day),
                ("month", project.max_tokens_per_month),
            )
            if limit
        ]
        closest.append(max(candidates, key=lambda item: item["percent"]))
    closest.sort(key=lambda item: -item["percent"])
    closest = [item for item in closest if item["percent"]][:5]

    providers = [
        {
            "provider": name,
            "calls": counts["calls"],
            "failed": counts["failed"],
            "failed_percent": round(counts["failed"] * 100 / counts["calls"], 1),
        }
        for name, counts in sorted(calls_by_provider.items(), key=lambda item: -item[1]["calls"])
        if counts["calls"]
    ]

    return {
        "tiles": tiles,
        "has_calls": bool(current["calls"]),
        "chart": chart,
        "hourly": hourly,
        "legend": legend if with_projects else [],
        "closest": closest if with_projects else [],
        "failures": calls_in_range.filter(status_code__gte=400)
        .select_related("project")
        .order_by("-started_at")[:5],
        "providers": providers,
    }


class OverviewView(DashboardMixin, TemplateView):
    template_name = "gateway/overview.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        user = self.request.user
        chosen = self.request.GET.get("range", "")
        range_key = chosen if chosen in OVERVIEW_RANGES else "7d"
        can_see_usage = can_view(user, Usage)
        return super().get_context_data(
            range_key=range_key,
            ranges=[
                {"label": label, "url": f"?range={key}", "selected": key == range_key}
                for key, label in (("24h", "24 hours"), ("7d", "7 days"), ("30d", "30 days"))
            ],
            can_add_project=has_model_perm(user, "add", Project),
            can_see_usage=can_see_usage,
            can_see_projects=can_view(user, Project),
            overview=get_overview(timezone.now(), range_key, with_projects=can_view(user, Project))
            if can_see_usage
            else None,
            **kwargs,
        )
