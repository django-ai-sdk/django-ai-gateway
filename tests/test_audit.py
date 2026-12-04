import pytest
from django.core.management import call_command

from django_ai_gateway.models import AuditEvent, Project
from tests.conftest import STAFF_PASSWORD
from tests.test_models import acme, nebul, openrouter  # noqa: F401

pytestmark = pytest.mark.django_db


def latest(action):
    return AuditEvent.objects.filter(action=action).latest("pk")


def test_dashboard_change_records_who_what_and_before_after(admin_client, acme):
    admin_client.post(f"/projects/{acme.pk}/name/", {"name": "Acme Groep"}, REMOTE_ADDR="10.0.0.7")
    event = latest("rename")
    assert (event.actor_name, event.source, event.target_type, event.target_id) == ("admin", "DASHBOARD", "project", acme.pk)
    assert event.changes == {"name": ["Acme", "Acme Groep"]}
    assert event.ip_address == "10.0.0.7"


def test_limits_record_only_changed_fields(admin_client, acme):
    admin_client.post(f"/projects/{acme.pk}/limits/", {"max_tokens_per_day_on": "on", "max_tokens_per_day": "400K", "max_requests_per_minute_on": "on", "max_requests_per_minute": "600", "max_open_streams_on": "on", "max_open_streams": "20"})
    assert latest("limits").changes == {"tokens a day": [None, 400_000]}


def test_provider_keys_are_never_stored(admin_client, acme, nebul):
    row = acme.project_providers.get(provider=nebul)
    admin_client.post(f"/projects/{acme.pk}/providers/{row.pk}/key/", {"api_key": "sk-secret-new"})
    event = latest("replace_key")
    assert "sk-secret-new" not in str(event.changes) and event.changes == {"key for Nebul": [None, "replaced"]}


def test_delete_keeps_the_target_id(admin_client):
    project = Project.objects.create(slug="gone", name="Gone")
    admin_client.post(f"/projects/{project.pk}/delete/")
    event = latest("delete")
    assert (event.target_id, event.target_name) == (project.pk, "Gone")


def test_provider_change_lists_alias_differences(admin_client, openrouter):
    alias = openrouter.aliases.get()
    endpoints = list(openrouter.endpoints.order_by("pk"))
    data = {
        "name": "OpenRouter", "endpoints-TOTAL_FORMS": "2", "endpoints-INITIAL_FORMS": "2",
        "aliases-TOTAL_FORMS": "1", "aliases-INITIAL_FORMS": "1",
        "aliases-0-id": alias.pk, "aliases-0-name": "pony-xs", "aliases-0-provider_model": alias.provider_model,
        "aliases-0-parameters": '{"reasoning": {"effort": "low"}}',
    }
    for index, endpoint in enumerate(endpoints):
        data |= {f"endpoints-{index}-id": endpoint.pk, f"endpoints-{index}-schema": endpoint.schema,
                 f"endpoints-{index}-base_url": endpoint.base_url, f"endpoints-{index}-auth_scheme": endpoint.auth_scheme}
    assert admin_client.post(f"/providers/{openrouter.pk}/", data).status_code == 302
    assert latest("change").changes == {
        "alias pony-xs": [alias.provider_model, {"model": alias.provider_model, "parameters": {"reasoning": {"effort": "low"}}}]
    }


def test_sign_in_and_failed_sign_in_are_recorded(client, django_user_model):
    django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
    client.post("/login/", {"login": "staff", "password": "wrong-password-123"})
    assert latest("login_failed").actor_name == "staff"
    assert not AuditEvent.objects.filter(changes__icontains="wrong-password").exists()


def test_commands_are_recorded(acme):
    call_command("issue_virtual_key", "acme", stdout=open("/dev/null", "w"))
    event = latest("issue_virtual_key")
    assert event.source == "COMMAND" and event.actor_name.endswith("(command line)")
    assert event.changes["virtual key"][1].startswith("vk_")


def test_audit_page_for_superusers_only(admin_client, client, django_user_model, acme):
    admin_client.post(f"/projects/{acme.pk}/disable/")
    page = admin_client.get("/audit/?source=DASHBOARD").content.decode()
    assert "Disabled" in page and "Acme" in page
    client.force_login(django_user_model.objects.create_user("plain", password=STAFF_PASSWORD, is_staff=True))
    assert client.get("/audit/").status_code in (302, 403)
