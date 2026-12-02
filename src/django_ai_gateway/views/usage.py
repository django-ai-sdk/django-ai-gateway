from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.views.generic import ListView

from django_ai_gateway.models import DailyUsage, Project, Provider, Usage
from django_ai_gateway.views.base import (
    DashboardMixin,
    can_view,
    get_duration_percentile,
    query_with,
    read_int,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet


USAGE_RANGES = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "all": None,
}
USAGE_STATUS_CODES = (200, 400, 401, 403, 404, 413, 415, 429, 500, 502, 504)
USAGE_RANGE_LABELS = {"24h": "24 hours", "7d": "7 days", "30d": "30 days", "all": "All"}


class UsageListView(DashboardMixin, ListView):
    template_name = "gateway/usage_list.html"
    paginate_by = 100
    filter_names = ("provider", "status_code", "project")

    def has_permission(self) -> bool:
        return can_view(self.request.user, Usage)

    def get_filtered(self) -> QuerySet[Usage]:
        params = self.request.GET
        rows = Usage.objects.all()
        if provider := params.get("provider"):
            rows = rows.filter(provider=provider)
        if (status_code := read_int(params, "status_code")) is not None:
            rows = rows.filter(status_code=status_code)
        if (project := read_int(params, "project")) is not None:
            rows = rows.filter(project_id=project)
        if model := params.get("model"):
            rows = rows.filter(model=model)
        if days := USAGE_RANGES[self.get_range()]:
            rows = rows.filter(started_at__gte=timezone.now() - days)
        return rows

    def get_queryset(self) -> QuerySet[Usage]:
        return self.get_filtered().order_by("-started_at", "-pk")

    def paginate_queryset(self, queryset: Any, page_size: int) -> tuple[Any, Any, Any, bool]:
        paginator, page, rows, has_other_pages = super().paginate_queryset(queryset, page_size)
        ids = list(rows.values_list("pk", flat=True))
        page.object_list = list(
            Usage.objects.filter(pk__in=ids)
            .select_related("project")
            .order_by("-started_at", "-pk")
        )
        return paginator, page, page.object_list, has_other_pages

    def get_range(self) -> str:
        chosen = self.request.GET.get("range", "")
        return chosen if chosen in USAGE_RANGES else "7d"

    def get_totals(self) -> dict[str, Any]:
        params = self.request.GET
        range_key = self.get_range()
        counts_all_days = range_key == "all" and not (
            params.get("status_code") or params.get("model")
        )
        if counts_all_days:
            days = DailyUsage.objects.all()
            if provider := params.get("provider"):
                days = days.filter(provider=provider)
            if (project := read_int(params, "project")) is not None:
                days = days.filter(project_id=project)
            totals = days.aggregate(
                calls=Coalesce(Sum("calls"), 0),
                input_tokens=Coalesce(Sum("input_tokens"), 0),
                output_tokens=Coalesce(Sum("output_tokens"), 0),
                failed=Coalesce(Sum("failed"), 0),
            )
        else:
            totals = self.get_filtered().aggregate(
                calls=Count("pk"),
                input_tokens=Coalesce(Sum("input_tokens"), 0),
                output_tokens=Coalesce(Sum("output_tokens"), 0),
                failed=Count("pk", filter=Q(status_code__gte=400)),
            )
        calls = totals["calls"]
        totals["p95"] = (
            get_duration_percentile(self.get_filtered(), calls, 95) if range_key == "24h" else None
        )
        totals["failed_percent"] = round(totals["failed"] * 100 / calls, 1) if calls else 0
        return totals

    def get_filters(self) -> list[dict[str, Any]]:
        params = self.request.GET
        options = {
            "provider": [(slug, slug) for slug in Provider.objects.values_list("slug", flat=True)],
            "status_code": [(str(code), str(code)) for code in USAGE_STATUS_CODES],
            "project": [(str(pk), name) for pk, name in Project.objects.values_list("pk", "name")],
        }
        titles = {"provider": "Provider", "status_code": "Status", "project": "Project"}
        filters = []
        for name in self.filter_names:
            current = params.get(name)
            choices = [
                {"label": "All", "url": query_with(params, **{name: None}), "selected": not current}
            ]
            choices += [
                {
                    "label": label,
                    "url": query_with(params, **{name: value}),
                    "selected": current == value,
                }
                for value, label in options[name]
            ]
            selected = next((c["label"] for c in choices[1:] if c["selected"]), current)
            filters.append(
                {"name": name, "title": titles[name], "choices": choices, "selected": selected}
            )
        return filters

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        params = self.request.GET
        names = (*self.filter_names, "model", "range")
        filtered = any(params.get(name) for name in names)
        current = self.get_range()
        return super().get_context_data(
            filters=self.get_filters(),
            ranges=[
                {"label": label, "url": query_with(params, range=key), "selected": key == current}
                for key, label in USAGE_RANGE_LABELS.items()
            ],
            model=params.get("model", ""),
            model_clear_url=query_with(params, model=None),
            totals=self.get_totals(),
            one_project=read_int(params, "project") is not None,
            today=timezone.now().date(),
            filtered=filtered,
            clear_url=query_with(params, **dict.fromkeys(names)),
            page_query=query_with(params).lstrip("?"),
            **kwargs,
        )
