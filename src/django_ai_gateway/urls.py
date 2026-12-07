from __future__ import annotations

from django.urls import path

from django_ai_gateway.views import audit, overview, projects, providers, usage

app_name = "dashboard"

urlpatterns = [
    path("", overview.OverviewView.as_view(), name="overview"),
    path("projects/", projects.ProjectListView.as_view(), name="projects"),
    path("projects/new/", projects.ProjectAddView.as_view(), name="project_add"),
    path("projects/<int:pk>/", projects.ProjectDetailView.as_view(), name="project"),
    path(
        "projects/<int:pk>/virtual-key/",
        projects.IssueVirtualKeyView.as_view(),
        name="project_issue_key",
    ),
    path(
        "projects/<int:pk>/disable/", projects.DisableProjectView.as_view(), name="project_disable"
    ),
    path("projects/<int:pk>/enable/", projects.EnableProjectView.as_view(), name="project_enable"),
    path("projects/<int:pk>/delete/", projects.ProjectDeleteView.as_view(), name="project_delete"),
    path(
        "projects/<int:pk>/<slug:section>/",
        projects.ProjectDetailView.as_view(),
        name="project_section",
    ),
    path(
        "projects/<int:pk>/providers/<int:connection>/<slug:section>/",
        projects.ProjectDetailView.as_view(),
        name="project_connection",
    ),
    path("providers/", providers.ProviderListView.as_view(), name="providers"),
    path("providers/new/", providers.ProviderEditView.as_view(), name="provider_add"),
    path("providers/<int:pk>/", providers.ProviderEditView.as_view(), name="provider"),
    path(
        "providers/<int:pk>/delete/", providers.ProviderDeleteView.as_view(), name="provider_delete"
    ),
    path(
        "providers/<int:pk>/endpoints/<int:endpoint>/check/",
        providers.EndpointCheckView.as_view(),
        name="endpoint_check",
    ),
    path("usage/", usage.UsageListView.as_view(), name="usage"),
    path("audit/", audit.AuditListView.as_view(), name="audit"),
]
