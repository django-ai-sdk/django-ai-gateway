import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from django_ai_gateway.models import ApiStyle, Endpoint, Project, ProjectProvider, Provider
from django_ai_gateway.views.providers import EndpointCheck, check_endpoint

pytestmark = pytest.mark.django_db

KEY = "sk-check"


class Upstream(BaseHTTPRequestHandler):
    """/open/* answers anyone, /locked/* wants KEY, /html/* is not an API."""

    def do_GET(self):
        authorized = self.headers.get("Authorization") == f"Bearer {KEY}" or self.headers.get("x-api-key") == KEY
        status, body = 404, {}
        if self.path.startswith("/locked/") and not authorized:
            status = 401
        elif self.path in ("/open/models", "/locked/models"):
            status, body = 200, {"data": [{"id": "a"}, {"id": "b"}]}
        elif self.path in ("/open/v1/models", "/locked/v1/models") and "anthropic-version" in self.headers:
            status, body = 200, {"data": [{"id": "claude"}]}
        elif self.path in ("/open/api/tags", "/locked/api/tags"):
            status, body = 200, {"models": []}
        elif self.path == "/html/models":
            status = 200
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode() if body else b"<html></html>")

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def provider():
    return Provider.objects.create(slug="local", name="Local")


def connect(provider, name, key):
    project = Project.objects.create(slug=name.lower(), name=name)
    return ProjectProvider.objects.create(project=project, provider=provider, api_key=key)


def endpoint(provider, upstream, style, path, auth="BEARER"):
    return Endpoint(provider=provider, api_style=style, base_url=upstream + path, auth_scheme=auth)


@pytest.mark.parametrize(
    ("style", "path", "auth", "expected"),
    [
        (ApiStyle.OPENAI, "/locked", "BEARER", EndpointCheck(True, "Works for Acme: 2 models.")),
        (ApiStyle.ANTHROPIC, "/locked", "X_API_KEY", EndpointCheck(True, "Works for Acme: 1 model.")),
        (ApiStyle.OLLAMA, "/open", "BEARER", EndpointCheck(True, "Works for Acme: 0 models.")),
        (ApiStyle.OLLAMA, "/open/v1", "BEARER", EndpointCheck(False, "Not found. Check the address and the API style.")),
        (ApiStyle.OPENAI, "/html", "BEARER", EndpointCheck(False, "Answered, but not as OpenAI-compatible.")),
    ],
)
def test_check_as_a_connected_project(upstream, provider, style, path, auth, expected):
    connection = connect(provider, "Acme", KEY)
    assert check_endpoint(endpoint(provider, upstream, style, path, auth), connection) == expected


def test_check_with_a_wrong_key(upstream, provider):
    connection = connect(provider, "Acme", "sk-wrong")
    locked = endpoint(provider, upstream, ApiStyle.OPENAI, "/locked")
    assert check_endpoint(locked, connection) == EndpointCheck(False, "Refused the key of Acme.")


def test_check_without_a_key_says_so(upstream, provider):
    connection = connect(provider, "Keyless", "")
    locked = endpoint(provider, upstream, ApiStyle.OPENAI, "/locked")
    assert check_endpoint(locked, connection) == EndpointCheck(False, "Wants a key. Keyless has none.")


def test_check_reports_an_unreachable_address(provider):
    unreachable = Endpoint(provider=provider, api_style=ApiStyle.OLLAMA, base_url="http://127.0.0.1:9")
    assert check_endpoint(unreachable, connect(provider, "Acme", "")) == EndpointCheck(False, "Can't reach this address.")


def test_check_view_prefers_a_project_with_a_key(admin_client, client, upstream, provider):
    saved = Endpoint.objects.create(provider=provider, api_style=ApiStyle.OPENAI, base_url=upstream + "/locked")
    url = f"/providers/{provider.pk}/endpoints/{saved.pk}/check/"
    page = f"/providers/{provider.pk}/"
    assert admin_client.post(url).status_code == 409
    assert "data-check=" not in admin_client.get(page).content.decode()
    connect(provider, "Aaa", "")
    connect(provider, "Acme", KEY)
    assert admin_client.post(url).json() == {"ok": True, "text": "Works for Acme: 2 models."}
    assert f'data-check="{url}"' in admin_client.get(page).content.decode()
    other = Provider.objects.create(slug="other", name="Other")
    assert admin_client.post(f"/providers/{other.pk}/endpoints/{saved.pk}/check/").status_code == 404
    assert admin_client.get(url).status_code == 405
    assert client.post(url).status_code == 302
