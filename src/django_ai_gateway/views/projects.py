from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.decorators import method_decorator
from django.utils.functional import cached_property
from django.views import View
from django.views.decorators.debug import sensitive_post_parameters
from django.views.generic import ListView, TemplateView

from django_ai_gateway.audit import get_changes
from django_ai_gateway.forms import (
    ACTIVE_PROVIDER_NOT_CONNECTED,
    ConnectProviderForm,
    NewProjectForm,
    ProjectLimitsForm,
    ProjectNameForm,
    ProjectParametersForm,
    ReplaceKeyForm,
)
from django_ai_gateway.models import Alias, DailyUsage, Project, ProjectProvider, Provider, Usage
from django_ai_gateway.views.base import (
    DashboardMixin,
    DeleteView,
    can_view,
    get_duration_percentile,
    has_model_perm,
    log_audit,
    read_int,
    tokens_sum,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.http import HttpRequest, HttpResponse


class ProjectListView(DashboardMixin, ListView):
    template_name = "gateway/project_list.html"
    paginate_by = 100

    def get_queryset(self) -> QuerySet[Project]:
        last_call = Usage.objects.filter(project=OuterRef("pk")).order_by("-started_at")
        return (
            Project.objects.select_related("provider")
            .annotate(last_call_at=Subquery(last_call.values("started_at")[:1]))
            .order_by("slug")
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        projects = context["object_list"]
        today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        is_today = Q(day=today.date())
        spent = {
            row["project_id"]: row
            for row in DailyUsage.objects.filter(
                project__in=[project.pk for project in projects],
                day__gte=today.replace(day=1).date(),
            )
            .values("project_id")
            .annotate(
                calls_today=Coalesce(Sum("calls", filter=is_today), 0),
                tokens_today=tokens_sum(is_today),
                tokens_this_month=tokens_sum(),
            )
        }
        for project in projects:
            row = spent.get(project.pk, {})
            project.calls_today = row.get("calls_today", 0)
            project.tokens_today = row.get("tokens_today", 0)
            project.tokens_this_month = row.get("tokens_this_month", 0)
            limits = [
                (project.tokens_today * 100 // limit, "of today's limit")
                for limit in [project.max_tokens_per_day]
                if limit
            ] + [
                (project.tokens_this_month * 100 // limit, "of this month's limit")
                for limit in [project.max_tokens_per_month]
                if limit
            ]
            tightest = max(limits, default=None)
            project.tightest = (
                {"percent": min(100, tightest[0]), "label": tightest[1]} if tightest else None
            )
        context["new_project_form"] = NewProjectForm(auto_id="new_%s")
        return context

    def has_permission(self) -> bool:
        return can_view(self.request.user, Project)


@method_decorator(sensitive_post_parameters(), name="dispatch")
class ProjectAddView(DashboardMixin, TemplateView):
    template_name = "gateway/project_add.html"

    def has_permission(self) -> bool:
        user = self.request.user
        return has_model_perm(user, "add", Project) and has_model_perm(user, "add", ProjectProvider)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("form", NewProjectForm())
        return super().get_context_data(**kwargs)

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        form = NewProjectForm(request.POST)
        if not form.is_valid():
            return self.render_to_response(self.get_context_data(form=form, invalid=True))
        with transaction.atomic():
            project = form.save()
        log_audit(
            request,
            "create",
            project,
            {"name": [None, project.name], "active provider": [None, str(project.provider)]},
        )
        return issue_key_response(request, project)


@dataclass(frozen=True, slots=True)
class ConnectionRow:
    pk: int
    provider: Provider
    provider_id: int
    key_state: str
    missing_models: list[str]


CONNECTION_SECTIONS = {"key", "disconnect"}
LIMIT_LABELS = {
    "max_tokens_per_month": "tokens a month",
    "max_tokens_per_day": "tokens a day",
    "max_requests_per_minute": "requests a minute",
    "max_open_streams": "streaming at once",
}
PROJECT_TABS = ("overview", "providers", "models", "limits", "settings")
RECENT_MODELS_DAYS = 7


def get_missing_models(project: Project, providers: list[Provider]) -> dict[int, list[str]]:
    """Per provider: model names used lately that the active provider maps and it does not."""
    if project.provider_id is None:
        return {}
    since = timezone.now() - timedelta(days=RECENT_MODELS_DAYS)
    used = (
        project.daily_usage.filter(day__gte=since.date()).values_list("model", flat=True).distinct()
    )
    mapped: dict[int, set[str]] = {}
    for provider_id, name in Alias.objects.filter(
        provider__in=[project.provider_id, *(provider.pk for provider in providers)],
        name__in=used,
    ).values_list("provider_id", "name"):
        mapped.setdefault(provider_id, set()).add(name)
    mapped_now = mapped.get(project.provider_id, set())
    return {
        provider.pk: sorted(mapped_now - mapped.get(provider.pk, set()))
        for provider in providers
        if provider.pk != project.provider_id
    }


@method_decorator(sensitive_post_parameters(), name="dispatch")
class ProjectDetailView(DashboardMixin, TemplateView):
    template_name = "gateway/project_detail.html"
    section_permissions = {
        "name": ("change", Project),
        "limits": ("change", Project),
        "parameters": ("change", Project),
        "active": ("change", Project),
        "connect": ("add", ProjectProvider),
        "key": ("change", ProjectProvider),
        "disconnect": ("delete", ProjectProvider),
    }

    def has_permission(self) -> bool:
        user = self.request.user
        if self.request.method != "POST":
            return can_view(user, Project)
        section = self.kwargs.get("section")
        if section not in self.section_permissions:
            raise Http404
        if (section in CONNECTION_SECTIONS) != ("connection" in self.kwargs):
            raise Http404
        action, model = self.section_permissions[self.kwargs["section"]]
        return has_model_perm(user, "change", Project) and has_model_perm(user, action, model)

    @cached_property
    def project(self) -> Project:
        return get_object_or_404(Project.objects.select_related("provider"), pk=self.kwargs["pk"])

    def get_connection(self) -> ProjectProvider:
        return get_object_or_404(
            ProjectProvider.objects.select_related("provider"),
            pk=self.kwargs["connection"],
            project=self.project,
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        project = self.project
        user = self.request.user
        can_edit = has_model_perm(user, "change", Project)
        can_connections = {
            action: can_edit and has_model_perm(user, action, ProjectProvider)
            for action in ("add", "change", "delete")
        }
        saved = list(
            project.project_providers.select_related("provider").order_by("provider__slug")
        )
        missing = get_missing_models(project, [connection.provider for connection in saved])
        connections = [
            ConnectionRow(
                pk=connection.pk,
                provider=connection.provider,
                provider_id=connection.provider_id,
                key_state=connection.get_key_state(),
                missing_models=missing.get(connection.provider_id, []),
            )
            for connection in saved
        ]
        tab = kwargs.pop("tab", None) or self.request.GET.get("tab")
        can_delete = has_model_perm(user, "delete", Project)
        setup_context = self.get_setup_context(project)
        has_calls = "setup" not in setup_context or setup_context["setup"]["first_call"]
        kwargs.setdefault("name_form", ProjectNameForm(instance=project))
        kwargs.setdefault("limits_form", ProjectLimitsForm(instance=project))
        kwargs.setdefault("parameters_form", ProjectParametersForm(project=project))
        kwargs.setdefault("connect_form", ConnectProviderForm(project=project))
        kwargs.setdefault("key_form", ReplaceKeyForm())
        return super().get_context_data(
            project=project,
            tab=tab if tab in PROJECT_TABS else "overview",
            can_edit=can_edit,
            can_connections=can_connections,
            can_connect_more=can_connections["add"]
            and kwargs["connect_form"].fields["provider"].queryset.exists(),
            connections=connections,
            can_delete=can_delete,
            delete_blockers=project.get_delete_blockers() if can_delete else [],
            gateway_url=settings.GATEWAY_PUBLIC_URL,
            **setup_context,
            stats=get_usage_stats(project, timezone.now())
            if has_calls and can_view(user, Usage)
            else None,
            **kwargs,
        )

    def get_setup_context(self, project: Project) -> dict[str, Any]:
        masked = f"<your key, vk_{project.virtual_key_prefix}_…>"
        context: dict[str, Any] = {"snippets": get_snippets(project, masked)}
        if project.disabled_at is None:
            setup = project.get_setup_steps()
            if not all(setup.values()):
                context["setup"] = setup
        return context

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        return getattr(self, f"post_{self.kwargs['section']}")(request, self.project)

    def show_errors(self, tab: str, **context: Any) -> HttpResponse:
        return self.render_to_response(self.get_context_data(tab=tab, invalid=True, **context))

    def go_to(self, tab: str) -> HttpResponse:
        return redirect(f"{reverse('dashboard:project', args=[self.project.pk])}?tab={tab}")

    def post_name(self, request: HttpRequest, project: Project) -> HttpResponse:
        form = ProjectNameForm(request.POST, instance=Project.objects.get(pk=project.pk))
        if not form.is_valid():
            return self.show_errors("settings", name_form=form, open_section="name")
        renamed = form.save()
        log_audit(request, "rename", project, {"name": [project.name, renamed.name]})
        messages.success(request, "Saved the name.")
        return self.go_to("settings")

    def post_limits(self, request: HttpRequest, project: Project) -> HttpResponse:
        form = ProjectLimitsForm(request.POST, instance=Project.objects.get(pk=project.pk))
        if not form.is_valid():
            return self.show_errors("limits", limits_form=form, open_section="limits")
        saved = form.save()
        log_audit(
            request,
            "limits",
            project,
            get_changes(
                {label: getattr(project, name) for name, label in LIMIT_LABELS.items()},
                {label: getattr(saved, name) for name, label in LIMIT_LABELS.items()},
            ),
        )
        messages.success(request, "Saved the limits. They apply within a second.")
        return self.go_to("limits")

    def post_parameters(self, request: HttpRequest, project: Project) -> HttpResponse:
        form = ProjectParametersForm(request.POST, project=project)
        if not form.is_valid():
            return self.show_errors("models", parameters_form=form)
        if changes := form.save():
            log_audit(request, "parameters", project, changes)
        messages.success(request, "Saved the model parameters. They apply within a second.")
        return self.go_to("models")

    def post_connect(self, request: HttpRequest, project: Project) -> HttpResponse:
        form = ConnectProviderForm(request.POST, project=project)
        if not form.is_valid():
            return self.show_errors("providers", connect_form=form, open_dialog="connect-dialog")
        with transaction.atomic():
            connection = form.save()
        log_audit(request, "connect", project, {"provider": [None, str(connection.provider)]})
        made_active = " and made it active" if form.cleaned_data["make_active"] else ""
        messages.success(request, f"Added {connection.provider}{made_active}.")
        return self.go_to("providers")

    def post_key(self, request: HttpRequest, project: Project) -> HttpResponse:
        connection = self.get_connection()
        form = ReplaceKeyForm(request.POST)
        if not form.is_valid():
            return self.show_errors(
                "providers", key_form=form, open_dialog="key-dialog", key_connection=connection
            )
        connection.api_key = form.cleaned_data["api_key"]
        connection.save(update_fields=["api_key", "updated_at"])
        log_audit(
            request, "replace_key", project, {f"key for {connection.provider}": [None, "replaced"]}
        )
        messages.success(request, f"Replaced the API key for {connection.provider}.")
        return self.go_to("providers")

    def post_disconnect(self, request: HttpRequest, project: Project) -> HttpResponse:
        connection = self.get_connection()
        if connection.provider_id == project.provider_id:
            messages.error(
                request, f"Make another provider active before removing {connection.provider}."
            )
        else:
            connection.delete()
            log_audit(
                request, "disconnect", project, {"provider": [str(connection.provider), None]}
            )
            messages.success(request, f"Removed {connection.provider}.")
        return self.go_to("providers")

    def post_active(self, request: HttpRequest, project: Project) -> HttpResponse:
        connection = (
            project.project_providers.select_related("provider")
            .filter(provider_id=read_int(request.POST, "provider"))
            .first()
        )
        if connection is None:
            messages.error(request, ACTIVE_PROVIDER_NOT_CONNECTED)
            return self.go_to("providers")
        previous = project.provider
        if previous != connection.provider:
            project.provider = connection.provider
            project.save(update_fields=["provider", "updated_at"])
            log_audit(
                request,
                "activate",
                project,
                {
                    "active provider": [
                        str(previous) if previous else None,
                        str(connection.provider),
                    ]
                },
            )
            messages.success(
                request,
                f"{connection.provider} is now the active provider.",
                extra_tags=f"undo {project.pk} {previous.pk}" if previous else "",
            )
        tab = request.POST.get("tab", "")
        return self.go_to(tab if tab in PROJECT_TABS else "overview")


def get_snippets(project: Project, token: str) -> list[dict[str, str]]:
    url = settings.GATEWAY_PUBLIC_URL
    alias = project.provider.aliases.order_by("name").first() if project.provider_id else None
    model = alias.name if alias else "your-model"
    return [
        {
            "hint": "Add to your Django app's environment.",
            "code": f"OPENAI_API_URL={url}/v1\nOPENAI_API_KEY={token}",
        },
        {
            "hint": "Python, openai package.",
            "code": f'from openai import OpenAI\n\nclient = OpenAI(base_url="{url}/v1", api_key="{token}")',
        },
        {
            "hint": "Python, anthropic package.",
            "code": f'from anthropic import Anthropic\n\nclient = Anthropic(base_url="{url}", api_key="{token}")',
        },
        {
            "hint": "From a terminal.",
            "code": (
                f"curl {url}/v1/chat/completions \\\n"
                f'  -H "Authorization: Bearer {token}" \\\n'
                '  -H "Content-Type: application/json" \\\n'
                f'  -d \'{{"model": "{model}", "messages": '
                '[{"role": "user", "content": "Hello"}]}\''
            ),
        },
    ]


USAGE_CHART_DAYS = 14


def get_usage_stats(project: Project, now: datetime) -> dict[str, Any]:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    is_today = Q(day=today.date())
    days_this_month = project.daily_usage.filter(day__gte=month.date())
    totals = days_this_month.aggregate(
        tokens_this_month=tokens_sum(),
        tokens_today=tokens_sum(is_today),
        calls_today=Coalesce(Sum("calls", filter=is_today), 0),
        errors_today=Coalesce(Sum("failed", filter=is_today), 0),
    )
    calls = totals["calls_today"]
    calls_today = project.usage.filter(started_at__gte=today)
    latency = {
        name: get_duration_percentile(calls_today, calls, percent)
        for name, percent in (("p50", 50), ("p95", 95))
    }
    first_day = today.date() - timedelta(days=USAGE_CHART_DAYS - 1)
    daily = dict(
        project.daily_usage.filter(day__gte=first_day)
        .values("day")
        .annotate(tokens=tokens_sum())
        .values_list("day", "tokens")
    )
    days = [first_day + timedelta(days=offset) for offset in range(USAGE_CHART_DAYS)]
    peak = max(daily.values(), default=0) or 1
    top_models = (
        days_this_month.values("model")
        .annotate(tokens=tokens_sum(), calls=Sum("calls"))
        .order_by("-tokens", "model")[:5]
    )

    def limit(used: int, maximum: int | None) -> dict[str, Any] | None:
        if not maximum:
            return None
        return {"max": maximum, "percent": min(100, used * 100 // maximum)}

    return {
        **totals,
        **latency,
        "error_percent": round(totals["errors_today"] * 100 / calls, 1) if calls else 0,
        "day_limit": limit(totals["tokens_today"], project.max_tokens_per_day),
        "month_limit": limit(totals["tokens_this_month"], project.max_tokens_per_month),
        "top_models": list(top_models),
        "chart": [
            {"day": day, "tokens": daily.get(day, 0), "percent": daily.get(day, 0) * 100 // peak}
            for day in days
        ],
        "usage_url": reverse("dashboard:usage") + f"?project={project.pk}",
    }


def issue_key_response(request: HttpRequest, project: Project) -> HttpResponse:
    replaced = bool(project.virtual_key_prefix)
    previous = project.virtual_key_prefix
    token = project.issue_virtual_key()
    log_audit(
        request,
        "issue_virtual_key",
        project,
        {
            "virtual key": [
                f"vk_{previous}_…" if previous else None,
                f"vk_{project.virtual_key_prefix}_…",
            ]
        },
    )
    context = {
        "project": project,
        "token": token,
        "replaced": replaced,
        "gateway_url": settings.GATEWAY_PUBLIC_URL,
        "snippets": get_snippets(project, token),
    }
    response = TemplateResponse(request, "gateway/virtual_key.html", context)
    add_never_cache_headers(response)
    return response


class ProjectActionView(DashboardMixin, View):
    http_method_names = ["post"]

    def has_permission(self) -> bool:
        return has_model_perm(self.request.user, "change", Project)

    def get_project(self) -> Project:
        return get_object_or_404(Project, pk=self.kwargs["pk"])


class IssueVirtualKeyView(ProjectActionView):
    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        return issue_key_response(request, self.get_project())


class DisableProjectView(ProjectActionView):
    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        project = self.get_project()
        if project.disabled_at is None:
            project.disable()
            log_audit(request, "disable", project, {"disabled": [False, True]})
            messages.success(request, f"Disabled {project.name}. New calls are refused.")
        return redirect("dashboard:project", pk=project.pk)


class EnableProjectView(ProjectActionView):
    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        project = self.get_project()
        if project.disabled_at is not None:
            project.enable()
            log_audit(request, "enable", project, {"disabled": [True, False]})
            messages.success(request, f"Enabled {project.name}. Calls work again.")
        return redirect("dashboard:project", pk=project.pk)


class ProjectDeleteView(DeleteView):
    model = Project
    list_name = "projects"
    detail_name = "project"

    def has_permission(self) -> bool:
        return has_model_perm(self.request.user, "delete", Project)
