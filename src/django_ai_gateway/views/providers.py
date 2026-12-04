from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.generic import ListView, TemplateView

from django_ai_gateway.audit import get_changes
from django_ai_gateway.forms import (
    AliasFormSet,
    EndpointFormSet,
    ProviderForm,
)
from django_ai_gateway.models import Project, Provider, Usage
from django_ai_gateway.views.base import (
    DashboardMixin,
    DeleteView,
    can_redirect_provider_keys,
    can_view,
    log_audit,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.http import HttpRequest, HttpResponse, QueryDict


def get_provider_state(provider: Provider) -> dict[str, Any]:
    state: dict[str, Any] = {"name": provider.name}
    for endpoint in provider.endpoints.all():
        state[f"endpoint {endpoint.get_schema_display()}"] = (
            f"{endpoint.base_url} ({endpoint.get_auth_scheme_display()})"
        )
    for alias in provider.aliases.all():
        state[f"alias {alias.name}"] = (
            {"model": alias.provider_model, "parameters": alias.parameters}
            if alias.parameters
            else alias.provider_model
        )
    return state


class ProviderListView(DashboardMixin, ListView):
    template_name = "gateway/provider_list.html"

    def get_queryset(self) -> QuerySet[Provider]:
        return (
            Provider.objects.prefetch_related("endpoints")
            .annotate(
                alias_count=Count("aliases", distinct=True),
                connected_count=Count("projects", distinct=True),
            )
            .order_by("slug")
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        since = timezone.now() - timedelta(hours=24)
        calls = {
            row["provider"]: row
            for row in Usage.objects.filter(started_at__gte=since)
            .values("provider")
            .annotate(calls=Count("pk"), failed=Count("pk", filter=Q(status_code__gte=400)))
        }
        active = dict(
            Project.objects.filter(provider__isnull=False)
            .values("provider")
            .annotate(count=Count("pk"))
            .values_list("provider", "count")
        )
        for provider in context["object_list"]:
            row = calls.get(provider.slug, {"calls": 0, "failed": 0})
            provider.calls_24h = row["calls"]
            provider.failed_percent_24h = (
                round(row["failed"] * 100 / row["calls"], 1) if row["calls"] else None
            )
            provider.active_count = active.get(provider.pk, 0)
        return context

    def has_permission(self) -> bool:
        return can_view(self.request.user, Provider)


class ProviderEditView(DashboardMixin, TemplateView):
    template_name = "gateway/provider_form.html"

    def has_permission(self) -> bool:
        user = self.request.user
        self.adding = "pk" not in self.kwargs
        if self.request.method == "POST" or self.adding:
            return can_redirect_provider_keys(user)
        return can_view(user, Provider)

    @cached_property
    def provider(self) -> Provider:
        return Provider() if self.adding else get_object_or_404(Provider, pk=self.kwargs["pk"])

    def get_forms(self, data: QueryDict | None = None) -> dict[str, Any]:
        form = ProviderForm(data, instance=self.provider)
        if data is not None:
            form.is_valid()
        return {
            "form": form,
            "endpoints": EndpointFormSet(data, instance=form.instance, prefix="endpoints"),
            "aliases": AliasFormSet(data, instance=form.instance, prefix="aliases"),
        }

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        provider = self.provider
        can_edit = can_redirect_provider_keys(self.request.user)
        if can_edit and "form" not in kwargs:
            kwargs |= self.get_forms()
        return super().get_context_data(
            provider=provider,
            adding=self.adding,
            can_edit=can_edit,
            endpoint_list=provider.endpoints.order_by("schema") if provider.pk else [],
            alias_list=provider.aliases.order_by("name") if provider.pk else [],
            delete_blockers=provider.get_delete_blockers() if provider.pk and can_edit else [],
            used_by=list(provider.projects.order_by("name"))
            if provider.pk and can_view(self.request.user, Project)
            else [],
            active_count=Project.objects.filter(provider=provider).count() if provider.pk else 0,
            **kwargs,
        )

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        forms = self.get_forms(request.POST)
        if not all(form.is_valid() for form in forms.values()):
            return self.render_to_response(
                self.get_context_data(
                    invalid=True, formsets=[forms["endpoints"], forms["aliases"]], **forms
                )
            )
        before = (
            get_provider_state(Provider.objects.get(pk=self.provider.pk))
            if self.provider.pk
            else {}
        )
        with transaction.atomic():
            provider = forms["form"].save()
            for name in ("endpoints", "aliases"):
                forms[name].instance = provider
                forms[name].save()
        log_audit(
            request,
            "create" if not before else "change",
            provider,
            get_changes(before, get_provider_state(provider)),
        )
        messages.success(request, f"Saved {provider.name}.")
        if "_continue" in request.POST:
            return redirect("dashboard:provider", pk=provider.pk)
        return redirect("dashboard:providers")


class ProviderDeleteView(DeleteView):
    model = Provider
    list_name = "providers"
    detail_name = "provider"

    def has_permission(self) -> bool:
        return can_redirect_provider_keys(self.request.user)
