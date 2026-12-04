from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.models import PermissionsMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db.models import Count, ProtectedError, Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from django_ai_gateway.audit import record_event
from django_ai_gateway.models import AuditSource

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.db.models import Model, QuerySet
    from django.http import HttpRequest, HttpResponse, HttpResponseBase, QueryDict

    from django_ai_gateway.models import Project, Provider, Usage

    User = AbstractBaseUser | AnonymousUser


def is_staff(user: User) -> bool:
    return bool(user.is_active and getattr(user, "is_staff", False))


def has_model_perm(user: User, action: str, model: type[Model]) -> bool:
    if not isinstance(user, PermissionsMixin):
        return False
    return user.has_perm(f"gateway.{action}_{model._meta.model_name}")


def is_superuser(user: User) -> bool:
    return isinstance(user, PermissionsMixin) and user.is_superuser


def can_redirect_provider_keys(user: User) -> bool:
    return is_superuser(user)


def can_view(user: User, model: type[Model]) -> bool:
    return has_model_perm(user, "view", model) or has_model_perm(user, "change", model)


def log_audit(
    request: HttpRequest,
    action: str,
    target: Project | Provider,
    changes: Mapping[str, list[Any]] | None = None,
) -> None:
    record_event(
        action, source=AuditSource.DASHBOARD, request=request, target=target, changes=changes
    )


class DashboardMixin(View):
    request: HttpRequest
    kwargs: dict[str, Any]

    def has_permission(self) -> bool:
        return True

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        if not is_staff(request.user):
            if request.user.is_authenticated:
                logout(request)
            return redirect_to_login(request.get_full_path())
        if not self.has_permission():
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def tokens_sum(only: Q | None = None) -> Any:
    return Coalesce(Sum("input_tokens", filter=only), 0) + Coalesce(
        Sum("output_tokens", filter=only), 0
    )


def raw_summary() -> dict[str, Any]:
    return {
        "calls": Count("pk"),
        "tokens": tokens_sum(),
        "failed": Count("pk", filter=Q(status_code__gte=400)),
    }


def daily_summary() -> dict[str, Any]:
    return {
        "calls": Coalesce(Sum("calls"), 0),
        "tokens": tokens_sum(),
        "failed": Coalesce(Sum("failed"), 0),
    }


def get_duration_percentile(rows: QuerySet[Usage], calls: int, percent: int) -> int | None:
    by_duration = rows.order_by("duration_ms").values_list("duration_ms", flat=True)
    return by_duration[min(calls - 1, calls * percent // 100)] if calls else None


def get_change(now_value: float | None, before: float | None) -> int | None:
    if not now_value or not before:
        return None
    return round((now_value - before) * 100 / before)


class DeleteView(DashboardMixin, TemplateView):
    template_name = "gateway/confirm_delete.html"
    model: type[Project] | type[Provider]
    list_name: str
    detail_name: str

    def get_object(self) -> Project | Provider:
        return get_object_or_404(self.model, pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        obj = self.get_object()
        return super().get_context_data(
            object=obj,
            blockers=obj.get_delete_blockers(),
            kind=self.model._meta.verbose_name,
            list_url=reverse(f"dashboard:{self.list_name}"),
            object_url=reverse(f"dashboard:{self.detail_name}", args=[obj.pk]),
            **kwargs,
        )

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        obj = self.get_object()
        pk = obj.pk
        try:
            obj.delete()
        except ProtectedError:
            messages.error(request, f"{obj} is still in use, so it can't be deleted.")
            return redirect(f"dashboard:{self.detail_name}", pk=obj.pk)
        obj.pk = pk
        log_audit(request, "delete", obj)
        messages.success(request, f"Deleted {obj}.")
        return redirect(f"dashboard:{self.list_name}")


def query_with(params: QueryDict, **changes: Any) -> str:
    query = params.copy()
    query.pop("page", None)
    for name, value in changes.items():
        if value is None:
            query.pop(name, None)
        else:
            query[name] = str(value)
    encoded = query.urlencode()
    return f"?{encoded}" if encoded else "?"


def read_int(params: QueryDict, name: str) -> int | None:
    value = params.get(name, "")
    return int(value) if value.isascii() and value.isdigit() else None
