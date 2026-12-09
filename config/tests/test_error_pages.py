"""Error pages and other screens Django would otherwise show in its own look."""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
from django.utils import translation
from django.views import defaults

User = get_user_model()

DJANGO_DEFAULTS = (
    "<h1>Not Found</h1>",
    "<h1>Server Error (500)</h1>",
    "<h1>403 Forbidden</h1>",
    "<h1>Bad Request (400)</h1>",
    "CSRF verification failed",
    "Django administration",
)


def assert_site_design(html):
    assert "css/app" in html
    assert 'class="topbar"' in html
    for text in DJANGO_DEFAULTS:
        assert text not in html


@pytest.fixture
def anna(db):
    return User.objects.create_user(
        email="anna@example.com", password="pw-123456!", name="Anna", language="en"
    )


@pytest.mark.django_db
def test_404_page_in_site_design(client):
    response = client.get("/no-such-page/")
    assert response.status_code == 404
    html = response.content.decode()
    assert_site_design(html)
    assert "Page not found" in html
    assert 'href="/wgs/"' in html


@pytest.mark.django_db
def test_404_for_logged_in_user_shows_their_name(client, anna):
    client.force_login(anna)
    html = client.get("/wgs/999999/expenses/").content.decode()
    assert "Page not found" in html
    assert "Anna" in html


@pytest.mark.django_db
def test_404_in_german(client):
    html = client.get("/no-such-page/", HTTP_ACCEPT_LANGUAGE="de").content.decode()
    assert "Seite nicht gefunden" in html


@pytest.mark.django_db
def test_403_page_shows_reason(rf):
    request = rf.get("/wgs/1/")
    request.user = User()
    with translation.override("en"):
        response = defaults.permission_denied(
            request, PermissionDenied("Only WG admins can invite flatmates.")
        )
    assert response.status_code == 403
    html = response.content.decode()
    assert_site_design(html)
    assert "No access" in html
    assert "Only WG admins can invite flatmates." in html


@pytest.mark.django_db
def test_400_page(rf):
    request = rf.get("/")
    request.user = User()
    with translation.override("en"):
        response = defaults.bad_request(request, Exception("bad"))
    assert response.status_code == 400
    html = response.content.decode()
    assert_site_design(html)
    assert "Something was wrong with that request" in html


def test_500_page_renders_without_request_context():
    # Django renders 500.html with no context at all: no user, no request.
    with translation.override("en"):
        response = defaults.server_error(RequestFactory().get("/"))
    assert response.status_code == 500
    html = response.content.decode()
    assert_site_design(html)
    assert "Something went wrong on our side" in html
    # Without a request there is no CSRF token, so no forms that would fail.
    assert "<form" not in html


@pytest.mark.django_db
def test_csrf_failure_page_in_site_design():
    client = Client(enforce_csrf_checks=True)
    response = client.post("/accounts/login/", {"username": "x", "password": "y"})
    assert response.status_code == 403
    html = response.content.decode()
    assert_site_design(html)
    assert "This form expired" in html
    assert 'href="/accounts/login/"' in html


@pytest.mark.django_db
def test_csrf_failure_in_german():
    client = Client(enforce_csrf_checks=True)
    html = client.post("/accounts/login/", {}, HTTP_ACCEPT_LANGUAGE="de").content.decode()
    assert "Dieses Formular ist abgelaufen" in html


def test_csrf_view_is_configured(settings):
    assert settings.CSRF_FAILURE_VIEW == "config.errors.csrf_failure"


@pytest.mark.django_db
def test_admin_carries_the_app_name(client):
    html = client.get("/admin/login/").content.decode()
    assert "WG Manager admin" in html
    assert "Django administration" not in html
    assert "--primary: #2f6f4f" in html  # the site's green accent


@pytest.mark.django_db
def test_api_browser_carries_the_app_name(client, anna):
    client.force_login(anna)
    html = client.get("/api/wgs/", HTTP_ACCEPT="text/html").content.decode()
    assert "WG Manager API" in html
    assert 'href="/wgs/"' in html
