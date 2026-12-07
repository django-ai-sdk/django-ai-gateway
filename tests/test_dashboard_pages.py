import re
from datetime import UTC, datetime

import pytest
from django.contrib.staticfiles import finders

from django_ai_gateway.models import Alias, Endpoint, Project, ProjectProvider, Provider, ApiStyle, Usage
from django_ai_gateway.snapshot import build_snapshot
from django_ai_gateway.views.projects import get_snippets
from tests.conftest import STAFF_PASSWORD, add_totp, store_call, store_calls

pytestmark = pytest.mark.django_db

PROVIDER_KEYS = ("sk-or-pages", "sk-nebul-pages")


@pytest.fixture
def provider():
    provider = Provider.objects.create(slug="openrouter", name="OpenRouter")
    Endpoint.objects.create(provider=provider, api_style=ApiStyle.OPENAI, base_url="https://openrouter.ai/api/v1")
    Alias.objects.create(provider=provider, name="pony-xs", provider_model="openai/gpt-oss-120b:nitro")
    return provider


@pytest.fixture
def project(provider):
    nebul = Provider.objects.create(slug="nebul", name="Nebul")
    project = Project.objects.create(slug="acme", name="Acme", provider=provider)
    ProjectProvider.objects.create(project=project, provider=provider, api_key=PROVIDER_KEYS[0])
    ProjectProvider.objects.create(project=project, provider=nebul, api_key=PROVIDER_KEYS[1])
    project.issue_virtual_key()
    store_call(
        project=project,
        provider="openrouter",
        model="pony-xs",
        provider_model="openai/gpt-oss-120b:nitro",
        input_tokens=1234,
        output_tokens=56,
        status_code=502,
        duration_ms=4321,
        started_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
    )
    return project


def flatten(html):
    return re.sub(r"\s+", " ", re.sub(r">\s+<", "><", html))


def get_page(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    page = flatten(response.content.decode())
    assert "gateway/css/app.css" in page
    assert "admin/" not in page
    assert not any(key in page for key in PROVIDER_KEYS)
    return page


def test_static_files_are_vendored():
    for path in ("gateway/css/app.css", "gateway/js/app.js", "gateway/js/basecoat.min.js", "gateway/js/sidebar.min.js"):
        assert finders.find(path), path


def test_admin_is_gone(admin_client):
    from django.conf import settings

    assert "django.contrib.admin" not in settings.INSTALLED_APPS
    assert admin_client.get("/admin/").status_code == 404


def test_login_page(client):
    page = get_page(client, "/login/")
    assert 'id="login-form"' in page
    assert 'name="login"' in page and 'name="password"' in page
    assert 'id="passkey_login"' in page and 'action="/mfa/webauthn/login/"' in page
    assert "mfa/js/webauthn.js" in page
    assert 'id="sidebar"' not in page and "sign up" not in page.lower()


def test_overview(admin_client, project):
    page = get_page(admin_client, "/")
    assert 'id="sidebar"' in page
    assert page.index("Projects") < page.index("Providers") < page.index("Usage")
    assert 'action="/logout/"' in page
    assert 'href="/projects/new/"' in page


def test_project_list_masks_the_virtual_key(admin_client, project):
    page = get_page(admin_client, "/projects/")
    assert "vk_" not in page and "Virtual key" not in page
    assert 'class="badge"' in page and "Ready" in page
    assert "OpenRouter" in page and "No token limit" in page and "Never" not in page
    assert 'id="project-list"' in page


def test_disabled_project_shows_a_badge(admin_client, project):
    project.disable()
    page = get_page(admin_client, "/projects/")
    assert 'data-variant="destructive"' in page and "Disabled" in page


def test_project_page_has_tabs_and_header_actions(admin_client, project):
    page = get_page(admin_client, f"/projects/{project.pk}/")
    for name in ("overview", "providers", "limits", "settings"):
        assert f'id="tab-{name}"' in page and f'id="panel-{name}"' in page
    assert 'aria-selected="true" tabindex="0" data-tab="overview"' in page
    assert "Active: OpenRouter" in page and "Routing to <b" in page
    assert f"vk_{project.virtual_key_prefix}_XXXXXX</span>" in page
    assert f'action="/projects/{project.pk}/virtual-key/"' in page
    assert f'href="/projects/{project.pk}/delete/"' not in page
    assert "It has call history." in page and 'aria-describedby="delete-blocker"' in page
    assert 'name="project_providers-TOTAL_FORMS"' not in page
    assert 'aria-selected="true" tabindex="0" data-tab="limits"' in get_page(admin_client, f"/projects/{project.pk}/?tab=limits")


def test_connections_are_read_only_rows_with_actions(admin_client, project):
    page = get_page(admin_client, f"/projects/{project.pk}/?tab=providers")
    assert page.count("Key saved") == 2 and "Make active" in page
    assert page.count('<span class="active-dot">Active</span>') == 1
    assert "Make another provider active first." in page
    assert 'data-open-dialog="key-dialog"' in page and 'id="key-dialog"' in page
    assert "data-1p-ignore" in page
    assert 'name="project_providers-0-provider"' not in page


def test_project_add_page(admin_client, provider):
    page = get_page(admin_client, "/projects/new/")
    assert "One project per customer or app" in page and 'name="api_key"' in page
    assert 'name="provider"' in page and "Add one later" in page and "Routing" not in page
    page = get_page(admin_client, "/projects/")
    assert 'data-open-dialog="new-project-sheet"' in page and 'id="new-project-sheet"' in page and 'id="new_slug"' in page


def test_project_delete_page(admin_client, project):
    page = get_page(admin_client, f"/projects/{project.pk}/delete/")
    assert "cannot be deleted" in page


def test_provider_list(admin_client, provider):
    page = get_page(admin_client, "/providers/")
    assert "OpenRouter" in page and 'href="/providers/new/"' in page


def test_provider_change(admin_client, project, provider):
    page = get_page(admin_client, f"/providers/{provider.pk}/")
    assert "Endpoints" in page and "Aliases" in page
    assert 'id="endpoints-group"' in page and 'id="aliases-group"' in page
    assert "https://openrouter.ai/api/v1" in page


def test_provider_add_and_delete_pages(admin_client, provider):
    get_page(admin_client, "/providers/new/")
    get_page(admin_client, f"/providers/{provider.pk}/delete/")


def test_usage_list_with_range_totals_and_filters(admin_client, project):
    page = get_page(admin_client, "/usage/?range=all")
    assert 'class="filter-menu relative"' in page and 'aria-label="Time range"' in page
    assert "4.3 s" in page and "1,234 <span" in page and "56 <span" in page
    assert 'class="badge" data-variant="destructive">502<' in page and "row-failed" in page
    assert "502 Bad Gateway" in page and 'id="call-' in page and "data-toggle-row" in page
    assert '<dt>Calls</dt><dd> 1 </dd>' in page and "1.2K" in page
    assert "openai/gpt-oss-120b:nitro" in page
    page = get_page(admin_client, f"/usage/?range=all&provider=openrouter&status_code=502&project={project.pk}")
    assert "4.3 s" in page and "Clear all filters" in page and "<th scope=\"col\">Project</th>" not in page
    page = get_page(admin_client, "/usage/?range=all&model=pony-xs")
    assert 'aria-label="Remove the model filter pony-xs"' in page and "4.3 s" in page
    assert "No matching usage" in get_page(admin_client, "/usage/?model=other")


def test_usage_empty_state(admin_client, project):
    assert "No matching usage" in get_page(admin_client, "/usage/?status_code=999")
    Usage.objects.update(started_at=datetime(2020, 1, 1, tzinfo=UTC))
    assert "No matching usage" in get_page(admin_client, "/usage/?range=24h")
    assert 'aria-current="true">7 days' in get_page(admin_client, "/usage/?range=nonsense")


def test_usage_none_yet(admin_client):
    assert "No usage yet" in get_page(admin_client, "/usage/")


def test_usage_pagination(admin_client, project):
    rows = [Usage(project=project, provider="openrouter", model="m", provider_model="m", status_code=200, duration_ms=1, started_at=datetime(2026, 11, 1, tzinfo=UTC)) for _ in range(120)]
    store_calls(rows)
    page = get_page(admin_client, "/usage/?range=all&provider=openrouter")
    assert "Page 1 of 2" in page and "page=2" in page
    assert "Page 2 of 2" in get_page(admin_client, "/usage/?range=all&provider=openrouter&page=2")


def test_virtual_key_page_shows_the_token_once(admin_client, project):
    response = admin_client.post(f"/projects/{project.pk}/virtual-key/")
    assert "no-store" in response["Cache-Control"]
    page = response.content.decode()
    assert "gateway/css/app.css" in page
    assert "won&#x27;t see it again" in page or "won't see it again" in page
    token = page.split('id="virtual-key">')[1].split("</pre>")[0]
    key_box = 1
    assert page.count(token) == key_box + len(get_snippets(project, token))
    assert "OPENAI_API_URL=http://localhost:8080/v1" in page and 'data-copy="#virtual-key"' in page
    assert "The previous key stopped working" in page
    assert build_snapshot().get_project(token).slug == "acme"
    assert not any(key in page for key in PROVIDER_KEYS)
    assert token not in get_page(admin_client, "/projects/")


def test_password_change_is_gone(admin_client):
    from django.urls import NoReverseMatch, reverse

    for url in ("/password/", "/password/change/", "/password/reset/", "/signup/", "/email/"):
        assert admin_client.get(url).status_code == 404, url
    for name in ("account_change_password", "account_reset_password", "account_signup"):
        with pytest.raises(NoReverseMatch):
            reverse(name)
    assert "Change password" not in get_page(admin_client, "/")


def test_mfa_pages(client, admin_user):
    client.force_login(admin_user)
    page = get_page(client, "/mfa/")
    assert 'id="sidebar"' in page and "Passkeys" in page and "Authenticator app" in page
    assert 'href="/mfa/webauthn/add/"' in page and 'href="/mfa/totp/deactivate/"' in page
    assert "Sign-in security" in page
    assert 'name="password"' in get_page(client, "/reauthenticate/?next=/mfa/webauthn/add/")
    response = client.post("/reauthenticate/", {"password": STAFF_PASSWORD, "next": "/mfa/webauthn/add/"})
    assert response.status_code == 302 and response["Location"] == "/mfa/webauthn/add/"
    page = get_page(client, "/mfa/webauthn/add/")
    assert 'id="mfa_webauthn_add"' in page and "creation_options" in page
    assert 'name="passwordless"' in page
    assert "No security keys" in get_page(client, "/mfa/webauthn/")
    assert "Deactivate" in get_page(client, "/mfa/totp/deactivate/")
    assert "Recovery" in get_page(client, "/mfa/recovery-codes/generate/")


def test_totp_activate_and_recovery_codes_pages(client, django_user_model):
    user = django_user_model.objects.create_user("fresh", password=STAFF_PASSWORD, is_staff=True)
    client.post("/login/", {"login": "fresh", "password": STAFF_PASSWORD})
    assert client.session["_auth_user_id"] == str(user.pk)
    assert client.get("/").url == "/mfa/"
    assert client.get("/mfa/totp/activate/").url.startswith("/reauthenticate/")
    client.post("/reauthenticate/", {"password": STAFF_PASSWORD})
    page = get_page(client, "/mfa/totp/activate/")
    assert "data:image/svg+xml" in page and 'name="code"' in page
    assert 'id="authenticator_secret"' in page
    add_totp(user)
    client.post("/mfa/recovery-codes/generate/")
    page = get_page(client, "/mfa/recovery-codes/")
    assert 'id="recovery_codes"' in page


def test_logout_page(admin_client):
    page = get_page(admin_client, "/logout/")
    assert 'action="/logout/"' in page and 'method="post"' in page


def test_no_page_shows_a_stored_key(admin_client, project, provider):
    urls = ["/", "/projects/", f"/projects/{project.pk}/", "/projects/new/", f"/projects/{project.pk}/delete/", "/providers/", f"/providers/{provider.pk}/", "/usage/", "/mfa/"]
    for url in urls:
        get_page(admin_client, url)


@pytest.mark.django_db
def test_permission_denied_page_is_styled(client):
    from django.contrib.auth.models import User

    user = User.objects.create_user("plain", password="a-long-test-password-1", is_staff=True)
    add_totp(user)
    client.force_login(user)
    response = client.get("/providers/new/")
    assert response.status_code == 403
    assert "Not allowed" in response.content.decode()


def test_usage_stats_for_a_project(project):
    from django_ai_gateway.views.projects import get_usage_stats

    store_call(
        project=project,
        provider="openrouter",
        model="pony-xs",
        provider_model="openai/gpt-oss-120b:nitro",
        input_tokens=10,
        output_tokens=None,
        status_code=200,
        duration_ms=100,
        started_at=datetime(2026, 11, 30, 23, 0, tzinfo=UTC),
    )
    project.max_tokens_per_day = 2580
    stats = get_usage_stats(project, datetime(2026, 12, 1, 12, 0, tzinfo=UTC))
    assert stats["tokens_today"] == 1290 and stats["tokens_this_month"] == 1290
    assert stats["calls_today"] == 1 and stats["errors_today"] == 1 and stats["error_percent"] == 100
    assert stats["p50"] == stats["p95"] == 4321
    assert stats["day_limit"] == {"max": 2580, "percent": 50} and stats["month_limit"] is None
    assert stats["top_models"] == [{"model": "pony-xs", "tokens": 1290, "calls": 1}]
    assert len(stats["chart"]) == 14 and stats["chart"][-1]["percent"] == 100
    assert stats["chart"][-2]["tokens"] == 10
    assert stats["usage_url"] == f"/usage/?project={project.pk}"


def test_usage_stats_without_calls(project):
    from django_ai_gateway.views.projects import get_usage_stats

    stats = get_usage_stats(project, datetime(2027, 3, 1, tzinfo=UTC))
    assert stats["calls_today"] == 0 and stats["p50"] is None and stats["error_percent"] == 0
    assert stats["top_models"] == [] and all(bar["percent"] == 0 for bar in stats["chart"])


def test_disable_and_enable_from_the_header_menu(admin_client, project):
    admin_client.post(f"/projects/{project.pk}/disable/")
    page = get_page(admin_client, f"/projects/{project.pk}/?tab=settings")
    assert f'action="/projects/{project.pk}/enable/"' in page and "since " in page and ">Disabled<" in page
    admin_client.post(f"/projects/{project.pk}/enable/")
    project.refresh_from_db()
    assert project.disabled_at is None


def test_first_virtual_key_needs_no_confirmation(admin_client, provider):
    project = Project.objects.create(slug="fresh", name="Fresh")
    page = get_page(admin_client, f"/projects/{project.pk}/")
    assert "Issue key" in page and 'data-confirm-title="Issue a new virtual key?"' not in page
    assert f'href="/projects/{project.pk}/delete/"' in page
    assert 'role="alertdialog"' in page and 'data-confirm-pending="Deleting…"' in page


def test_section_errors_show_under_the_field(admin_client, project):
    url = f"/projects/{project.pk}/limits/"
    page = admin_client.post(url, {"max_tokens_per_day_on": "on", "max_tokens_per_day": "lots"}).content.decode()
    assert "Enter a whole number, such as 400000 or 400K." in page
    assert 'id="id_max_tokens_per_day_error"' in page and 'aria-describedby="id_max_tokens_per_day_error"' in page
    assert '<details class="settings-section" open>' in page
    page = admin_client.post(f"/projects/{project.pk}/name/", {"name": ""}).content.decode()
    assert "Enter a name, for example Acme web." in page
    project.refresh_from_db()
    assert project.name == "Acme"


def test_limits_switch_off_and_accept_short_numbers(admin_client, project):
    data = {"max_tokens_per_month_on": "on", "max_tokens_per_month": "6M", "max_tokens_per_day_on": "on", "max_tokens_per_day": "400,000", "max_requests_per_minute": "600"}
    assert admin_client.post(f"/projects/{project.pk}/limits/", data).status_code == 302
    project.refresh_from_db()
    assert (project.max_tokens_per_month, project.max_tokens_per_day, project.max_requests_per_minute, project.max_open_streams) == (6_000_000, 400_000, None, None)
    page = get_page(admin_client, f"/projects/{project.pk}/?tab=limits")
    assert "<dt>Tokens a month</dt>" in page and 'title="6,000,000"' in page and re.search(r">\s?6M\s?<", page)
    assert "No limit" in page and 'value="6,000,000"' in page
    page = admin_client.post(f"/projects/{project.pk}/limits/", {"max_open_streams_on": "on"}).content.decode()
    assert "Enter a number, or switch this limit off." in page


def test_connect_a_provider_from_the_dialog(admin_client, project):
    spare = Provider.objects.create(slug="spare", name="Spare")
    url = f"/projects/{project.pk}/connect/"
    assert admin_client.post(url, {"provider": spare.pk, "api_key": "sk-spare", "make_active": "on"}).status_code == 302
    project.refresh_from_db()
    assert project.provider == spare and project.project_providers.get(provider=spare).api_key == "sk-spare"
    page = admin_client.post(url, {"provider": spare.pk}).content.decode()
    assert "data-open-on-load" in page and "Select a valid choice" in page


def test_provider_page_shows_api_styles_as_cards_with_their_route(admin_client, provider):
    page = get_page(admin_client, f"/providers/{provider.pk}/")
    assert 'name="endpoint-openai-base_url"' in page and 'name="endpoint-ollama-base_url"' in page
    assert "Anthropic-compatible" in page and "/v1/messages" in page
    assert 'placeholder="http://localhost:11434"' in page and 'placeholder="sure-xs"' in page
    assert "Remove" in page and "Delete?" not in page


def test_new_project_is_ready_in_one_step(admin_client, provider):
    response = admin_client.post("/projects/new/", {"name": "New", "slug": "new", "provider": provider.pk, "api_key": "sk-new"})
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    project = Project.objects.get(slug="new")
    assert project.provider == provider and project.project_providers.get().api_key == "sk-new"
    assert project.get_status() == "READY" and project.max_requests_per_minute == 600
    page = response.content.decode()
    assert "Virtual key for New" in page and "sk-new" not in page


def test_new_project_without_provider_or_with_errors(admin_client, provider):
    page = admin_client.post("/projects/new/", {"name": "", "slug": "Bad slug!"}).content.decode()
    assert "Enter a name, for example Acme web." in page and "Use only lowercase letters" in page
    assert not Project.objects.exists()
    assert admin_client.post("/projects/new/", {"name": "Bare", "slug": "bare"}).status_code == 200
    assert Project.objects.get(slug="bare").get_status() == "NEEDS_PROVIDER"


def test_success_message_is_a_toast(admin_client, project):
    page = admin_client.post(f"/projects/{project.pk}/disable/", follow=True).content.decode()
    assert 'class="toast"' in page and "Disabled Acme." in page and "toast.min.js" in page


def test_status_says_whether_a_project_takes_calls(admin_client, project, provider):
    fresh = Project.objects.create(slug="fresh", name="Fresh")
    page = get_page(admin_client, "/projects/")
    assert "Ready" in page and "Needs a provider" in page and "Active</span>" not in page
    fresh.provider = provider
    fresh.save()
    assert "Needs a key" in get_page(admin_client, "/projects/")
    fresh.disable()
    assert fresh.get_status() == "DISABLED"


def test_setup_checklist_until_the_first_call(admin_client, provider):
    fresh = Project.objects.create(slug="fresh", name="Fresh", provider=provider)
    page = get_page(admin_client, f"/projects/{fresh.pk}/")
    assert "Finish setting up Fresh" in page and 'Connect a provider<span class="sr-only">: done' in page
    assert 'Issue the virtual key<span class="sr-only">: to do' in page and "Show setup code" not in page
    fresh.issue_virtual_key()
    page = get_page(admin_client, f"/projects/{fresh.pk}/")
    assert "Show setup code" in page and f"vk_{fresh.virtual_key_prefix}_…" in page
    store_call(project=fresh, provider="openrouter", model="pony-xs", provider_model="x", status_code=200, duration_ms=1, started_at=datetime(2026, 12, 1, tzinfo=UTC))
    assert "Finish setting up" not in get_page(admin_client, f"/projects/{fresh.pk}/")


def test_slug_is_fixed_once_created(admin_client, project, provider):
    page = get_page(admin_client, f"/projects/{project.pk}/?tab=settings")
    assert 'name="slug"' not in page and "Can't be changed." in page
    assert 'name="slug"' not in get_page(admin_client, f"/providers/{provider.pk}/")
    assert 'name="slug"' in get_page(admin_client, "/projects/new/")
    assert admin_client.post(f"/projects/{project.pk}/name/", {"name": "Acme", "slug": "renamed"}).status_code == 302
    project.refresh_from_db()
    assert project.slug == "acme"


def test_overview_compares_periods_and_stacks_projects(project):
    from django_ai_gateway.views.overview import get_overview

    store_call(project=project, provider="nebul", model="pony-xs", provider_model="x", input_tokens=100, output_tokens=0, status_code=200, duration_ms=200, started_at=datetime(2026, 11, 24, 9, 0, tzinfo=UTC))
    project.max_tokens_per_day = 2580
    project.save()
    data = get_overview(datetime(2026, 12, 1, 12, 0, tzinfo=UTC), "7d")
    calls, tokens, failed, p95 = data["tiles"]
    assert (calls["value"], tokens["value"], failed["value"], p95["value"]) == (1, 1290, 100.0, 4321)
    assert tokens["change"] == 1190 and calls["change"] == 0
    assert len(data["chart"]) == 7 and data["chart"][-1]["total"] == 1290
    assert data["legend"] == [{"name": "Acme", "tokens": 1290, "share": 100, "url": f"/projects/{project.pk}/"}]
    assert data["closest"][0]["percent"] == 50 and data["providers"][0]["failed_percent"] == 100.0
    assert [call.status_code for call in data["failures"]] == [502]
    hourly = get_overview(datetime(2026, 12, 1, 12, 0, tzinfo=UTC), "24h")
    assert len(hourly["chart"]) == 24 and hourly["hourly"]


def test_overview_page(admin_client, project):
    page = get_page(admin_client, "/?range=30d")
    assert 'aria-current="true">30 days' in page and "Tokens</h2>" in page or "No calls in this period" in page
    assert 'href="/projects/new/"' in page


def test_sidebar_remembers_being_collapsed(admin_client, project):
    page = get_page(admin_client, "/")
    assert 'aria-hidden="false"' in page and 'aria-label="Hide navigation"' in page and "sidebar-peek" in page
    assert page.count('id="content"') == 1
    admin_client.cookies["sidebar"] = "closed"
    page = get_page(admin_client, "/")
    assert 'aria-hidden="true" data-initial-open="false" inert' in page


def test_passkey_page_buttons_are_links(admin_client):
    page = get_page(admin_client, "/mfa/")
    assert '<a href="/mfa/webauthn/add/" class="btn w-fit" data-size="sm">' in page
    assert "&lt; a" not in page and "< a href" not in page
