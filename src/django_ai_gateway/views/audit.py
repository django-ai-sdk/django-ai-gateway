from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.views.generic import ListView

from django_ai_gateway.models import AuditEvent, AuditSource
from django_ai_gateway.views.base import DashboardMixin, can_view, query_with

if TYPE_CHECKING:
    from django.db.models import QuerySet


class AuditListView(DashboardMixin, ListView):
    template_name = "gateway/audit_list.html"
    paginate_by = 50

    def has_permission(self) -> bool:
        return can_view(self.request.user, AuditEvent)

    def get_queryset(self) -> QuerySet[AuditEvent]:
        params = self.request.GET
        events = AuditEvent.objects.all()
        if params.get("source") in AuditSource.values:
            events = events.filter(source=params["source"])
        if search := params.get("q", "").strip():
            events = events.filter(
                Q(actor_name__icontains=search)
                | Q(action__icontains=search)
                | Q(target_name__icontains=search)
            )
        return events

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        params = self.request.GET
        selected = params.get("source", "")
        sources = [("", "All"), *AuditSource.choices]
        return super().get_context_data(
            sources=[
                {
                    "label": label,
                    "selected": value == selected,
                    "url": query_with(params, source=value or None),
                }
                for value, label in sources
            ],
            search=params.get("q", ""),
            page_query=query_with(params).lstrip("?"),
            **kwargs,
        )
