import os
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection

from django_ai_gateway.fields import get_fernet
from django_ai_gateway.models import Alias, AuthScheme, Endpoint, Project, ProjectProvider, Provider, ApiStyle, Usage
from django_ai_gateway.utils import hash_token
from django_ai_gateway.snapshot import SnapshotStore, build_snapshot, get_config_fingerprint
from django_ai_gateway.usage import load_token_totals
from tests.conftest import STAFF_PASSWORD, add_totp, store_call, store_calls

pytestmark = pytest.mark.django_db


@pytest.fixture
def openrouter():
    provider = Provider.objects.create(slug="openrouter", name="OpenRouter")
    Endpoint.objects.create(provider=provider, api_style=ApiStyle.OPENAI, base_url="https://openrouter.ai/api/v1")
    Endpoint.objects.create(provider=provider, api_style=ApiStyle.ANTHROPIC, base_url="https://openrouter.ai/api")
    Alias.objects.create(provider=provider, name="pony-xs", provider_model="openai/gpt-oss-120b:nitro")
    return provider


@pytest.fixture
def nebul():
    provider = Provider.objects.create(slug="nebul", name="Nebul")
    Endpoint.objects.create(provider=provider, api_style=ApiStyle.OPENAI, base_url="https://api.inference.nebul.io/v1")
    Alias.objects.create(provider=provider, name="pony-xs", provider_model="openai/gpt-oss-120b")
    return provider


@pytest.fixture
def acme(openrouter, nebul):
    project = Project.objects.create(slug="acme", name="Acme")
    ProjectProvider.objects.create(project=project, provider=openrouter, api_key="sk-or-acme")
    ProjectProvider.objects.create(project=project, provider=nebul, api_key="sk-nebul-acme")
    project.provider = openrouter
    project.save()
    return project


class TestSnapshot:
    def test_project_view_has_active_provider_key_endpoints_aliases(self, acme):
        token = acme.issue_virtual_key()
        view = build_snapshot().get_project(token)
        assert (view.slug, view.provider, view.api_key) == ("acme", "openrouter", "sk-or-acme")
        assert view.get_endpoint(ApiStyle.ANTHROPIC).base_url == "https://openrouter.ai/api"
        assert view.get_provider_model("pony-xs") == "openai/gpt-oss-120b:nitro"
        assert view.get_provider_model("other") == "other"

    def test_swap_uses_the_other_connection(self, acme, nebul):
        token = acme.issue_virtual_key()
        acme.provider = nebul
        acme.save()
        view = build_snapshot().get_project(token)
        assert (view.provider, view.api_key) == ("nebul", "sk-nebul-acme")
        assert view.get_provider_model("pony-xs") == "openai/gpt-oss-120b"
        assert view.get_endpoint(ApiStyle.ANTHROPIC) is None

    def test_disabled_project_and_unconnected_provider_are_left_out(self, acme, openrouter):
        token = acme.issue_virtual_key()
        acme.disable()
        assert build_snapshot().get_project(token) is None
        other = Project.objects.create(slug="other", name="Other", provider=openrouter)
        other_token = other.issue_virtual_key()
        assert build_snapshot().get_project(other_token) is None

    def test_load_is_five_queries(self, acme, django_assert_num_queries):
        acme.issue_virtual_key()
        with django_assert_num_queries(5):
            build_snapshot()

    def test_parameters_follow_the_active_provider_and_project_wins(self, acme, openrouter, nebul):
        from django_ai_gateway.models import ProjectParameters

        token = acme.issue_virtual_key()
        router_alias = openrouter.aliases.get()
        router_alias.parameters = {"reasoning": {"effort": "high"}, "temperature": 0.2}
        router_alias.save()
        nebul_alias = nebul.aliases.get()
        nebul_alias.parameters = {"chat_template_kwargs": {"enable_thinking": False}}
        nebul_alias.save()
        ProjectParameters.objects.create(project=acme, alias=router_alias, parameters={"reasoning": {"effort": "low"}})
        view = build_snapshot().get_project(token)
        assert view.get_parameters("pony-xs") == (
            {"reasoning": {"effort": "high"}, "temperature": 0.2},
            {"reasoning": {"effort": "low"}},
        )
        assert view.get_parameters("other") == ()
        acme.provider = nebul
        acme.save()
        assert build_snapshot().get_project(token).get_parameters("pony-xs") == (
            {"chat_template_kwargs": {"enable_thinking": False}},
        )

    def test_fingerprint_sees_edits_and_deletes(self, acme, openrouter):
        before = get_config_fingerprint()
        Alias.objects.filter(provider=openrouter).update(provider_model="x", updated_at=datetime.now(UTC) + timedelta(seconds=1))
        edited = get_config_fingerprint()
        Endpoint.objects.filter(provider=openrouter, api_style=ApiStyle.ANTHROPIC).delete()
        assert len({before, edited, get_config_fingerprint()}) == 3

    def test_new_virtual_key_replaces_old(self, acme):
        old = acme.issue_virtual_key()
        new = acme.issue_virtual_key()
        snapshot = build_snapshot()
        assert snapshot.get_project(old) is None
        assert snapshot.get_project(new).slug == "acme"
        assert new.startswith(f"vk_{acme.virtual_key_prefix}_")
        assert Project.objects.get(pk=acme.pk).virtual_key_hash == hash_token(new)


@pytest.mark.django_db(transaction=True)
async def test_store_refreshes_and_keeps_last_good(acme_async):
    store, token = acme_async
    await store.arefresh()
    assert store.current.get_project(token).provider == "openrouter"
    original = store.current
    await store.arefresh()
    assert store.current is original


@pytest.fixture
def acme_async(transactional_db, openrouter, nebul):
    project = Project.objects.create(slug="acme", name="Acme")
    ProjectProvider.objects.create(project=project, provider=openrouter, api_key="k")
    project.provider = openrouter
    project.save()
    return SnapshotStore(), project.issue_virtual_key()


class TestModels:
    def test_one_endpoint_per_schema(self, openrouter):
        with pytest.raises(IntegrityError):
            Endpoint.objects.create(provider=openrouter, api_style=ApiStyle.OPENAI, base_url="https://x.test/v1")


class TestEncryption:
    def test_stored_encrypted_read_plain(self, acme):
        row = ProjectProvider.objects.get(project=acme, provider__slug="openrouter")
        with connection.cursor() as cursor:
            cursor.execute("SELECT api_key FROM gateway_projectprovider WHERE id = %s", [row.pk])
            stored = cursor.fetchone()[0]
        assert "sk-or-acme" not in stored
        assert row.api_key == "sk-or-acme"

    def test_rotate_keys_moves_to_newest(self, acme, settings):
        old_key = settings.GATEWAY_FERNET_KEYS[0]
        new_key = Fernet.generate_key().decode()
        settings.GATEWAY_FERNET_KEYS = [new_key, old_key]
        get_fernet.cache_clear()
        call_command("rotate_keys", stdout=open(os.devnull, "w"))
        settings.GATEWAY_FERNET_KEYS = [new_key]
        get_fernet.cache_clear()
        assert ProjectProvider.objects.get(project=acme, provider__slug="nebul").api_key == "sk-nebul-acme"

    def test_missing_fernet_keys_fail_loudly(self, settings):
        from django.core.exceptions import ImproperlyConfigured

        settings.GATEWAY_FERNET_KEYS = []
        get_fernet.cache_clear()
        with pytest.raises(ImproperlyConfigured):
            get_fernet()


def test_token_totals_for_limits(acme):
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    common = {"project": acme, "provider": "openrouter", "model": "m", "provider_model": "m", "status_code": 200, "duration_ms": 1}
    store_call(**common, input_tokens=10, output_tokens=5, started_at=now)
    store_call(**common, input_tokens=None, output_tokens=3, started_at=now)
    store_call(**common, input_tokens=100, output_tokens=0, started_at=today - timedelta(days=40))
    day, month = load_token_totals(today, today.replace(day=1))[acme.pk]
    assert day == 18
    assert month >= 18




class TestDashboard:
    def post_project(self, admin_client, project=None, provider=None, connections=(), **extra):
        url = f"/projects/{project.pk}/" if project else "/projects/new/"
        data = {
            "slug": "beta", "name": "Beta", "provider": provider.pk if provider else "",
            "max_requests_per_minute": 600, "max_open_streams": 20,
            "project_providers-TOTAL_FORMS": len(connections), "project_providers-INITIAL_FORMS": 0,
            "project_providers-MIN_NUM_FORMS": 0, "project_providers-MAX_NUM_FORMS": 1000,
        }
        for index, (connected, key) in enumerate(connections):
            data[f"project_providers-{index}-provider"] = connected.pk
            data[f"project_providers-{index}-api_key"] = key
            data[f"project_providers-{index}-project"] = project.pk if project else ""
        return admin_client.post(url, data | extra)

    def test_connect_and_activate_in_one_save(self, admin_client, openrouter):
        assert admin_client.post("/projects/new/", {"name": "Beta", "slug": "beta", "provider": openrouter.pk, "api_key": "sk-1"}).status_code == 200
        project = Project.objects.get(slug="beta")
        assert project.provider == openrouter
        assert project.project_providers.get().api_key == "sk-1"

    def test_add_needs_connection_rights(self, client, django_user_model, openrouter):
        from django.contrib.auth.models import Permission

        user = django_user_model.objects.create_user("adder", password="a-long-test-password-1", is_staff=True)
        user.user_permissions.set(Permission.objects.filter(codename__in=["view_project", "add_project"]))
        add_totp(user)
        client.force_login(user)
        assert client.get("/projects/new/").status_code == 403

    def test_removing_the_active_connection_is_refused(self, admin_client, acme, openrouter):
        active = acme.project_providers.get(provider=openrouter)
        response = admin_client.post(f"/projects/{acme.pk}/providers/{active.pk}/disconnect/", follow=True)
        assert "Make another provider active before removing" in response.content.decode()
        assert acme.project_providers.count() == 2

    def test_removing_another_connection(self, admin_client, acme, nebul):
        other = acme.project_providers.get(provider=nebul)
        assert admin_client.post(f"/projects/{acme.pk}/providers/{other.pk}/disconnect/").status_code == 302
        assert list(acme.project_providers.values_list("provider__slug", flat=True)) == ["openrouter"]

    def test_replacing_a_key(self, admin_client, acme, nebul):
        row = acme.project_providers.get(provider=nebul)
        url = f"/projects/{acme.pk}/providers/{row.pk}/key/"
        page = admin_client.post(url, {"api_key": ""}).content.decode()
        assert "This field is required" in page and "data-open-on-load" in page
        assert admin_client.post(url, {"api_key": "sk-nebul-new"}).status_code == 302
        row.refresh_from_db()
        assert row.api_key == "sk-nebul-new"

    def test_switching_the_active_provider_offers_undo(self, admin_client, acme, openrouter, nebul):
        response = admin_client.post(f"/projects/{acme.pk}/active/", {"provider": nebul.pk, "tab": "providers"}, follow=True)
        assert Project.objects.get(pk=acme.pk).provider == nebul
        page = " ".join(response.content.decode().split())
        assert "Nebul is now the active provider." in page and f'name="provider" value="{openrouter.pk}"' in page
        assert response.redirect_chain[-1][0].endswith("?tab=providers")
        spare = Provider.objects.create(slug="spare", name="Spare")
        admin_client.post(f"/projects/{acme.pk}/active/", {"provider": spare.pk})
        assert Project.objects.get(pk=acme.pk).provider == nebul

    def test_unreadable_key_asks_to_reenter(self, admin_client, acme, openrouter):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE gateway_projectprovider SET api_key = 'garbage' WHERE project_id = %s", [acme.pk])
        page = admin_client.get(f"/projects/{acme.pk}/?tab=providers").content.decode()
        assert "paste it again" in page and "garbage" not in page

    def test_key_is_never_rendered(self, admin_client, acme):
        page = admin_client.get(f"/projects/{acme.pk}/").content.decode()
        assert "sk-or-acme" not in page and "sk-nebul-acme" not in page
        assert 'type="password"' in page

    def test_provider_with_endpoints_and_aliases(self, admin_client):
        data = {
            "name": "Local", "slug": "local",
            "endpoint-ollama-base_url": "http://localhost:11434", "endpoint-ollama-auth_scheme": "BEARER",
            "endpoint-openai-base_url": "", "endpoint-openai-auth_scheme": "BEARER",
            "aliases-TOTAL_FORMS": 1, "aliases-INITIAL_FORMS": 0,
            "aliases-0-name": "pony-xs", "aliases-0-provider_model": "llama3",
        }
        assert admin_client.post("/providers/new/", data).status_code == 302
        provider = Provider.objects.get(slug="local")
        assert provider.endpoints.get().api_style == "OLLAMA"
        assert provider.endpoints.get().base_url == "http://localhost:11434"
        assert provider.aliases.get().provider_model == "llama3"

    def test_emptying_an_address_removes_that_endpoint(self, admin_client, openrouter):
        data = {
            "name": "OpenRouter",
            "endpoint-openai-base_url": "https://openrouter.ai/api/v1", "endpoint-openai-auth_scheme": "BEARER",
            "endpoint-anthropic-base_url": "", "endpoint-anthropic-auth_scheme": "X_API_KEY",
            "aliases-TOTAL_FORMS": 0, "aliases-INITIAL_FORMS": 0,
        }
        assert admin_client.post(f"/providers/{openrouter.pk}/", data).status_code == 302
        assert list(openrouter.endpoints.values_list("api_style", flat=True)) == ["OPENAI"]

    def test_provider_url_validation_applies(self, admin_client):
        data = {
            "name": "Evil", "slug": "evil",
            "endpoint-openai-base_url": "http://169.254.169.254/latest", "endpoint-openai-auth_scheme": "BEARER",
            "aliases-TOTAL_FORMS": 0, "aliases-INITIAL_FORMS": 0,
        }
        response = admin_client.post("/providers/new/", data)
        assert response.status_code == 200
        assert "Use https" in response.content.decode()
        assert not Provider.objects.filter(slug="evil").exists()

    def test_delete_project(self, admin_client, acme):
        assert "Yes, delete" in admin_client.get(f"/projects/{acme.pk}/delete/").content.decode()
        assert admin_client.post(f"/projects/{acme.pk}/delete/").status_code == 302
        assert not Project.objects.filter(pk=acme.pk).exists()

    def test_project_with_usage_is_kept(self, admin_client, acme):
        store_call(project=acme, provider="openrouter", model="m", provider_model="m", status_code=200, duration_ms=1, started_at=datetime.now(UTC))
        assert "cannot be deleted" in admin_client.get(f"/projects/{acme.pk}/delete/").content.decode()
        admin_client.post(f"/projects/{acme.pk}/delete/")
        assert Project.objects.filter(pk=acme.pk).exists()

    def test_connected_provider_is_kept(self, admin_client, acme, openrouter, caplog):
        assert "Connected to Acme" in admin_client.get(f"/providers/{openrouter.pk}/delete/").content.decode()
        with caplog.at_level("INFO", logger="gateway.audit"):
            admin_client.post(f"/providers/{openrouter.pk}/delete/")
        assert Provider.objects.filter(pk=openrouter.pk).exists()
        assert "action=delete" not in caplog.text

    def test_delete_unused_provider(self, admin_client):
        provider = Provider.objects.create(slug="spare", name="Spare")
        assert admin_client.post(f"/providers/{provider.pk}/delete/").status_code == 302
        assert not Provider.objects.filter(pk=provider.pk).exists()


def test_corrupt_key_skips_only_that_project(acme, openrouter, caplog):
    token = acme.issue_virtual_key()
    other = Project.objects.create(slug="other", name="Other")
    ProjectProvider.objects.create(project=other, provider=openrouter, api_key="sk-other")
    other.provider = openrouter
    other.save()
    other_token = other.issue_virtual_key()
    with connection.cursor() as cursor:
        cursor.execute("UPDATE gateway_projectprovider SET api_key = 'garbage' WHERE project_id = %s", [acme.pk])
    snapshot = build_snapshot()
    assert snapshot.get_project(token) is None
    assert snapshot.get_project(other_token).api_key == "sk-other"
    assert "cannot be decrypted" in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_writer_inserts_rows(acme_async):
    from django_ai_gateway.usage import UsageWriter

    writer = UsageWriter()
    project_id = await Project.objects.values_list("pk", flat=True).aget(slug="acme")
    for _ in range(3):
        writer.record(Usage(project_id=project_id, provider="openrouter", model="m", provider_model="m", status_code=200, duration_ms=1, started_at=datetime.now(UTC)))
    await writer.aflush()
    assert await Usage.objects.acount() == 3


@pytest.fixture
def view_only_staff(client):
    from django.contrib.auth.models import Permission, User

    user = User.objects.create_user("viewer", password="a-long-test-password-1", is_staff=True)
    user.user_permissions.set(
        Permission.objects.filter(codename__in=["view_project", "view_projectprovider", "view_provider", "view_usage"])
    )
    add_totp(user)
    client.force_login(user)
    return client


class TestDashboardSecurity:
    def test_view_only_staff_never_see_provider_keys(self, view_only_staff, acme):
        page = view_only_staff.get(f"/projects/{acme.pk}/").content.decode()
        assert "Acme" in page
        assert "sk-or-acme" not in page and "sk-nebul-acme" not in page
        assert 'type="password"' not in page and "Issue new virtual key" not in page

    def test_view_only_staff_cannot_issue_keys(self, view_only_staff, acme):
        before = Project.objects.get(pk=acme.pk).virtual_key_hash
        response = view_only_staff.post(f"/projects/{acme.pk}/virtual-key/")
        assert response.status_code == 403
        assert Project.objects.get(pk=acme.pk).virtual_key_hash == before

    def test_view_only_staff_cannot_edit_or_disable(self, view_only_staff, acme):
        for section in ("name", "limits", "active", "connect"):
            assert view_only_staff.post(f"/projects/{acme.pk}/{section}/", {"name": "x"}).status_code == 403
        assert view_only_staff.post(f"/projects/{acme.pk}/disable/").status_code == 403
        assert view_only_staff.post(f"/projects/{acme.pk}/delete/").status_code == 403
        assert view_only_staff.get("/projects/new/").status_code == 403
        assert Project.objects.get(pk=acme.pk).disabled_at is None
        assert Project.objects.get(pk=acme.pk).name == "Acme"

    def test_unknown_section_is_not_found(self, admin_client, acme):
        assert admin_client.post(f"/projects/{acme.pk}/nonsense/").status_code == 404

    def test_project_editor_without_connection_rights(self, client, django_user_model, acme, openrouter, nebul):
        from django.contrib.auth.models import Permission

        user = django_user_model.objects.create_user("editor", password="a-long-test-password-1", is_staff=True)
        user.user_permissions.set(Permission.objects.filter(codename__in=["view_project", "change_project"]))
        add_totp(user)
        client.force_login(user)
        page = client.get(f"/projects/{acme.pk}/").content.decode()
        assert 'type="password"' not in page and "sk-or-acme" not in page
        assert "Add a provider" not in page and "Replace API key" not in page
        row = acme.project_providers.get(provider=nebul)
        assert client.post(f"/projects/{acme.pk}/providers/{row.pk}/key/", {"api_key": "sk-sneaky"}).status_code == 403
        assert client.post(f"/projects/{acme.pk}/connect/", {"provider": openrouter.pk}).status_code == 403
        assert client.post(f"/projects/{acme.pk}/active/", {"provider": nebul.pk}).status_code == 302
        assert Project.objects.get(pk=acme.pk).provider == nebul
        assert ProjectProvider.objects.get(project=acme, provider=nebul).api_key == "sk-nebul-acme"

    def test_issuing_is_logged_and_not_cached(self, admin_client, acme, caplog):
        with caplog.at_level("INFO", logger="gateway.audit"):
            response = admin_client.post(f"/projects/{acme.pk}/virtual-key/")
        assert "no-store" in response["Cache-Control"]
        token = response.content.decode().split('id="virtual-key">')[1].split("</pre>")[0]
        assert build_snapshot().get_project(token).slug == "acme"
        record = next(r for r in caplog.records if r.name == "gateway.audit")
        assert "action=issue_virtual_key" in record.getMessage() and "project=acme" in record.getMessage()
        assert "user=admin" in record.getMessage()
        assert token not in caplog.text

    def test_issuing_needs_post(self, admin_client, acme):
        before = Project.objects.get(pk=acme.pk).virtual_key_hash
        assert admin_client.get(f"/projects/{acme.pk}/virtual-key/").status_code == 405
        assert Project.objects.get(pk=acme.pk).virtual_key_hash == before

    def test_token_is_not_kept_in_messages_or_session(self, admin_client, acme):
        response = admin_client.post(f"/projects/{acme.pk}/virtual-key/")
        token = response.content.decode().split('id="virtual-key">')[1].split("</pre>")[0]
        assert token not in str(dict(admin_client.session))
        assert token not in admin_client.get("/projects/").content.decode()

    def test_disable_action(self, admin_client, acme, caplog):
        with caplog.at_level("INFO", logger="gateway.audit"):
            response = admin_client.post(f"/projects/{acme.pk}/disable/")
        assert response.status_code == 302
        assert Project.objects.get(pk=acme.pk).disabled_at is not None
        assert "action=disable project=acme" in caplog.text

    def test_usage_cannot_be_deleted(self, admin_client, acme):
        from django.urls import get_resolver

        store_call(project=acme, provider="openrouter", model="m", provider_model="m", status_code=200, duration_ms=1, started_at=datetime.now(UTC))
        assert admin_client.post("/usage/", {"action": "delete"}).status_code == 405
        assert Usage.objects.count() == 1
        names = [name for name in get_resolver().reverse_dict if isinstance(name, str)]
        assert not [name for name in names if "usage" in name and name != "usage"]

    def test_only_superusers_edit_providers(self, view_only_staff, openrouter):
        from django.contrib.auth.models import Permission, User

        user = User.objects.get(username="viewer")
        user.user_permissions.add(*Permission.objects.filter(codename__in=["add_provider", "change_provider", "delete_provider", "change_endpoint"]))
        response = view_only_staff.post(f"/providers/{openrouter.pk}/", {"name": "x", "slug": "openrouter"})
        assert response.status_code == 403
        assert view_only_staff.get("/providers/new/").status_code == 403
        assert view_only_staff.post(f"/providers/{openrouter.pk}/delete/").status_code == 403
        page = view_only_staff.get(f"/providers/{openrouter.pk}/").content.decode()
        assert "https://openrouter.ai/api/v1" in page and "<input" not in page.split('id="content"')[1]

    def test_non_staff_are_sent_to_login(self, client, django_user_model, acme):
        user = django_user_model.objects.create_user("member", password="a-long-test-password-1")
        for url in ("/", "/projects/", f"/projects/{acme.pk}/", "/usage/"):
            client.force_login(user)
            response = client.get(url)
            assert response.status_code == 302 and response["Location"].startswith("/login/"), url
            assert "_auth_user_id" not in client.session
        response = client.post("/login/", {"login": "member", "password": "a-long-test-password-1"})
        assert response.status_code == 200 and "_auth_user_id" not in client.session
        assert "username and/or password you specified are not correct" in response.content.decode()

    def test_anonymous_are_sent_to_login(self, client):
        response = client.get("/projects/")
        assert response.status_code == 302 and response["Location"] == "/login/?next=/projects/"
        assert client.get("/projects/999/").status_code == 302
        assert client.get("/providers/999/").status_code == 302

    def test_staff_without_permissions_get_403(self, client, django_user_model, acme):
        user = django_user_model.objects.create_user("staff", password="a-long-test-password-1", is_staff=True)
        add_totp(user)
        client.force_login(user)
        assert "Nothing to show" in client.get("/").content.decode()
        for url in ("/projects/", f"/projects/{acme.pk}/", "/providers/", "/usage/"):
            assert client.get(url).status_code == 403, url

    def test_login_logout(self, client, django_user_model):
        django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
        response = client.post("/login/", {"login": "staff", "password": STAFF_PASSWORD})
        assert response.status_code == 302 and response["Location"] == "/"
        assert client.get("/login/").status_code == 302
        assert client.get("/logout/").status_code == 200
        assert "_auth_user_id" in client.session
        assert client.post("/logout/").status_code == 302
        assert client.get("/").status_code == 302
        assert "_auth_user_id" not in client.session

    def test_inactive_staff_cannot_log_in(self, client, django_user_model):
        django_user_model.objects.create_user("gone", password=STAFF_PASSWORD, is_staff=True, is_active=False)
        response = client.post("/login/", {"login": "gone", "password": STAFF_PASSWORD})
        assert response.status_code == 200 and "_auth_user_id" not in client.session

    def test_staff_without_second_factor_are_sent_to_set_one_up(self, client, django_user_model, settings):
        user = django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
        client.force_login(user)
        for url in ("/", "/projects/", "/usage/"):
            assert client.get(url)["Location"] == "/mfa/", url
        assert "Add a passkey or an authenticator app" in client.get("/mfa/").content.decode()
        settings.GATEWAY_REQUIRE_MFA = False
        assert client.get("/").status_code == 200

    def test_recovery_codes_alone_are_not_a_second_factor(self, client, django_user_model):
        from allauth.mfa.models import Authenticator

        user = django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
        Authenticator.objects.create(user=user, type=Authenticator.Type.RECOVERY_CODES, data={"seed": "00"})
        client.force_login(user)
        assert client.get("/")["Location"] == "/mfa/"

    def test_password_then_totp_login(self, client, django_user_model):
        from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value, yield_hotp_counters_from_time

        user = django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
        secret = add_totp(user)
        response = client.post("/login/", {"login": "staff", "password": STAFF_PASSWORD})
        assert response["Location"] == "/mfa/authenticate/"
        assert "_auth_user_id" not in client.session
        page = client.get("/mfa/authenticate/").content.decode()
        assert 'name="code"' in page and "gateway/css/app.css" in page
        assert client.post("/mfa/authenticate/", {"code": "000000"}).status_code == 200
        code = format_hotp_value(hotp_value(secret, next(yield_hotp_counters_from_time())))
        response = client.post("/mfa/authenticate/", {"code": code})
        assert response.status_code == 302 and response["Location"] == "/"
        assert client.get("/").status_code == 200

    def test_non_staff_are_refused_on_every_login_path(self, rf, django_user_model):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.contrib.sessions.backends.db import SessionStore

        from demo.auth import StaffAccountAdapter

        member = django_user_model.objects.create_user("member", password=STAFF_PASSWORD)
        staff = django_user_model.objects.create_user("staff", password=STAFF_PASSWORD, is_staff=True)
        request = rf.post("/mfa/webauthn/login/")
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        kwargs = {"email_verification": "none", "signal_kwargs": None, "email": None, "signup": False, "redirect_url": None}
        response = StaffAccountAdapter(request).pre_login(request, member, **kwargs)
        assert response.status_code == 302 and response["Location"] == "/login/"
        assert StaffAccountAdapter(request).pre_login(request, staff, **kwargs) is None
        assert not StaffAccountAdapter(request).is_open_for_signup(request)

    def test_passkey_relying_party_follows_settings(self, rf, settings):
        from allauth.core import context

        from demo.auth import GatewayMFAAdapter

        with context.request_context(rf.get("/", HTTP_HOST="admin.gateway.test")):
            assert GatewayMFAAdapter().get_public_key_credential_rp_entity() == {"id": "admin.gateway.test", "name": "AI Gateway"}
            settings.GATEWAY_WEBAUTHN_RP_ID = "gateway.test"
            assert GatewayMFAAdapter().get_public_key_credential_rp_entity()["id"] == "gateway.test"

    def test_login_locks_after_repeated_failures(self, client, django_user_model):
        from axes.models import AccessAttempt

        django_user_model.objects.create_superuser("root", password=STAFF_PASSWORD)
        for _ in range(4):
            assert client.post("/login/", {"login": "root", "password": "wrong"}).status_code == 200
        assert client.post("/login/", {"login": "root", "password": "wrong"}).status_code == 429
        assert AccessAttempt.objects.get(username="root").failures_since_start == 5
        client.post("/login/", {"login": "root", "password": STAFF_PASSWORD})
        assert "_auth_user_id" not in client.session


class TestValidation:
    @pytest.mark.parametrize("url", ["http://169.254.169.254/latest", "http://evil.test/v1", "ftp://x.test"])
    def test_provider_url_rejected(self, url):
        from django_ai_gateway.models import validate_provider_url

        with pytest.raises(ValidationError):
            validate_provider_url(url)

    @pytest.mark.parametrize("url", ["https://openrouter.ai/api/v1", "http://localhost:11434", "http://host.docker.internal:11434"])
    def test_provider_url_accepted(self, url):
        from django_ai_gateway.models import validate_provider_url

        validate_provider_url(url)

    def test_new_projects_get_default_caps(self):
        project = Project.objects.create(slug="fresh", name="Fresh")
        assert (project.max_open_streams, project.max_requests_per_minute) == (20, 600)

    def test_password_validators_on(self):
        from django.contrib.auth.password_validation import validate_password

        with pytest.raises(ValidationError):
            validate_password("short")


def test_rotate_refuses_unreadable_keys(acme):
    with connection.cursor() as cursor:
        cursor.execute("UPDATE gateway_projectprovider SET api_key = 'garbage' WHERE project_id = %s", [acme.pk])
    from django.core.management.base import CommandError

    with pytest.raises(CommandError, match="cannot be decrypted"):
        call_command("rotate_keys", stdout=open(os.devnull, "w"))




def test_writer_adds_calls_to_daily_usage(acme):
    from django_ai_gateway.models import DailyUsage

    started = datetime(2026, 12, 1, 23, 59, tzinfo=UTC)

    def call(status_code, input_tokens):
        return Usage(project=acme, provider="openrouter", model="pony-xs", provider_model="x", input_tokens=input_tokens, output_tokens=2, status_code=status_code, duration_ms=1, started_at=started)

    DailyUsage.objects.add_calls([call(200, 10), call(502, None)])
    DailyUsage.objects.add_calls([call(200, 5)])
    row = DailyUsage.objects.get()
    assert (row.day.isoformat(), row.calls, row.failed, row.input_tokens, row.output_tokens) == ("2026-12-01", 3, 1, 15, 6)


def test_missing_or_bad_fernet_keys_fail_the_system_check(settings):
    from django_ai_gateway.checks import check_fernet_keys

    assert check_fernet_keys() == []
    settings.GATEWAY_FERNET_KEYS = []
    get_fernet.cache_clear()
    assert [error.id for error in check_fernet_keys()] == ["django_ai_gateway.E001"]
    settings.GATEWAY_FERNET_KEYS = ["not-a-key"]
    get_fernet.cache_clear()
    assert [error.id for error in check_fernet_keys()] == ["django_ai_gateway.E001"]


def test_connection_key_state_never_exposes_the_key(acme, openrouter, nebul):
    saved = acme.project_providers.get(provider=openrouter)
    assert saved.get_key_state() == "saved"
    saved.api_key = ""
    assert saved.get_key_state() == "none"


def test_provider_page_hides_projects_without_project_access(client, django_user_model, acme, openrouter):
    from django.contrib.auth.models import Permission

    user = django_user_model.objects.create_user("viewer", password="a-long-test-password-1", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename="view_provider"))
    add_totp(user)
    client.force_login(user)
    page = client.get(f"/providers/{openrouter.pk}/").content.decode()
    assert "Acme" not in page


class TestModelParametersPages:
    def test_project_saves_and_clears_its_parameters(self, admin_client, acme, openrouter):
        from django_ai_gateway.models import ProjectParameters

        alias = openrouter.aliases.get()
        url = f"/projects/{acme.pk}/parameters/"
        page = admin_client.get(f"/projects/{acme.pk}/?tab=models").content.decode()
        assert f'name="alias_{alias.pk}"' in page and "OpenRouter" in page
        response = admin_client.post(url, {f"alias_{alias.pk}": '{"reasoning": {"effort": "low"}}'})
        assert response.status_code == 302
        assert ProjectParameters.objects.get(project=acme, alias=alias).parameters == {"reasoning": {"effort": "low"}}
        admin_client.post(url, {f"alias_{alias.pk}": ""})
        assert not ProjectParameters.objects.exists()

    def test_project_parameters_reject_bad_json_and_protected_fields(self, admin_client, acme, openrouter):
        alias = openrouter.aliases.get()
        url = f"/projects/{acme.pk}/parameters/"
        page = admin_client.post(url, {f"alias_{alias.pk}": "{nope"}).content.decode()
        assert "Enter a valid JSON" in page
        page = admin_client.post(url, {f"alias_{alias.pk}": '{"stream": false}'}).content.decode()
        assert "The gateway sets stream itself." in page

    def test_view_only_staff_cannot_save_parameters(self, view_only_staff, acme, openrouter):
        alias = openrouter.aliases.get()
        response = view_only_staff.post(f"/projects/{acme.pk}/parameters/", {f"alias_{alias.pk}": '{"a": 1}'})
        assert response.status_code == 403
