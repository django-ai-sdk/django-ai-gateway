from __future__ import annotations

import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.generic import ListView, TemplateView, View

from django_ai_gateway.audit import get_changes
from django_ai_gateway.forms import (
    AliasFormSet,
    ProviderForm,
    get_endpoint_forms,
)
from django_ai_gateway.forwarding import build_provider_url
from django_ai_gateway.models import (
    ApiStyle,
    AuthScheme,
    Endpoint,
    Project,
    ProjectProvider,
    Provider,
    Usage,
)
from django_ai_gateway.utils import parse_json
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
        state[f"endpoint {endpoint.get_api_style_display()}"] = (
            f"{endpoint.base_url} ({endpoint.get_auth_scheme_display()})"
        )
    for alias in provider.aliases.all():
        state[f"alias {alias.name}"] = (
            {"model": alias.provider_model, "parameters": alias.parameters}
            if alias.parameters
            else alias.provider_model
        )
    return state


CHECK_PATHS = {
    ApiStyle.OPENAI: "/v1/models",
    ApiStyle.ANTHROPIC: "/v1/models",
    ApiStyle.OLLAMA: "/api/tags",
}
MODEL_LIST_KEYS = {ApiStyle.OPENAI: "data", ApiStyle.ANTHROPIC: "data", ApiStyle.OLLAMA: "models"}
CHECK_TIMEOUT = 5
CHECK_MAX_BYTES = 1_000_000


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


@dataclass(frozen=True, slots=True)
class EndpointCheck:
    ok: bool
    text: str


def get_check_connection(provider_id: int) -> ProjectProvider | None:
    """A connected project to check as: the first with a key, else the first."""
    connections = list(
        ProjectProvider.objects.filter(provider_id=provider_id)
        .select_related("project")
        .order_by("project__name")
    )
    return next((c for c in connections if c.api_key), connections[0] if connections else None)


def check_endpoint(endpoint: Endpoint, connection: ProjectProvider) -> EndpointCheck:
    """Ask for the model list as this project. Only a list in the right shape proves the style."""
    style = ApiStyle(endpoint.api_style)
    project = connection.project.name
    url = build_provider_url(endpoint.base_url, style, CHECK_PATHS[style], "")
    headers = {"User-Agent": "django-ai-gateway"}
    if style == ApiStyle.ANTHROPIC:
        headers["anthropic-version"] = "2023-06-01"
    if api_key := connection.api_key:
        if endpoint.auth_scheme == AuthScheme.X_API_KEY:
            headers["x-api-key"] = api_key
        else:
            headers["Authorization"] = f"Bearer {api_key}"
    opener = urllib.request.build_opener(NoRedirects)
    request = urllib.request.Request(str(url), headers=headers)
    try:
        with opener.open(request, timeout=CHECK_TIMEOUT) as reply:
            body = parse_json(reply.read(CHECK_MAX_BYTES))
    except urllib.error.HTTPError as error:
        status = error.code
    except (urllib.error.URLError, OSError):
        return EndpointCheck(False, "Can't reach this address.")
    else:
        models = body.get(MODEL_LIST_KEYS[style]) if isinstance(body, dict) else None
        if not isinstance(models, list):
            return EndpointCheck(False, f"Answered, but not as {style.label}.")
        count = len(models)
        return EndpointCheck(
            True, f"Works for {project}: {count} model{'' if count == 1 else 's'}."
        )
    if status in (401, 403):
        if api_key:
            return EndpointCheck(False, f"Refused the key of {project}.")
        return EndpointCheck(False, f"Wants a key. {project} has none.")
    if status == 404:
        return EndpointCheck(False, "Not found. Check the address and the API style.")
    return EndpointCheck(False, f"Answered {status}.")


class EndpointCheckView(DashboardMixin, View):
    def has_permission(self) -> bool:
        return can_redirect_provider_keys(self.request.user)

    def post(self, request: HttpRequest, pk: int, endpoint: int) -> HttpResponse:
        saved = get_object_or_404(Endpoint, pk=endpoint, provider_id=pk)
        connection = get_check_connection(pk)
        if connection is None:
            return JsonResponse({"ok": False, "text": "Connect a project to check."}, status=409)
        check = check_endpoint(saved, connection)
        return JsonResponse({"ok": check.ok, "text": check.text})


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
            "endpoints": get_endpoint_forms(self.provider, data),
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
            endpoint_list=provider.endpoints.order_by("api_style") if provider.pk else [],
            alias_list=provider.aliases.order_by("name") if provider.pk else [],
            can_check=bool(provider.pk) and provider.project_providers.exists(),
            delete_blockers=provider.get_delete_blockers() if provider.pk and can_edit else [],
            used_by=list(provider.projects.order_by("name"))
            if provider.pk and can_view(self.request.user, Project)
            else [],
            active_count=Project.objects.filter(provider=provider).count() if provider.pk else 0,
            **kwargs,
        )

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        forms = self.get_forms(request.POST)
        endpoint_forms = forms["endpoints"]
        if not all(
            [
                *(form.is_valid() for form in endpoint_forms),
                forms["form"].is_valid(),
                forms["aliases"].is_valid(),
            ]
        ):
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
            for endpoint_form in endpoint_forms:
                endpoint_form.save_for(provider)
            forms["aliases"].instance = provider
            forms["aliases"].save()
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
