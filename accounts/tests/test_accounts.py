import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

pytestmark = pytest.mark.django_db

User = get_user_model()

SIGNUP = {
    "email": "anna@example.com",
    "name": "Anna",
    "language": "de",
    "password1": "a-long-safe-pass-42",
    "password2": "a-long-safe-pass-42",
}


def test_create_user_uses_email():
    user = User.objects.create_user(email="Anna@EXAMPLE.com", name="Anna", password="x")
    assert user.email == "Anna@example.com"
    assert user.check_password("x")
    assert not user.is_staff
    assert str(user) == "Anna"


def test_create_user_requires_email():
    with pytest.raises(ValueError):
        User.objects.create_user(email="", name="Nobody")


def test_create_superuser():
    admin = User.objects.create_superuser(email="root@example.com", name="Root", password="x")
    assert admin.is_staff and admin.is_superuser


def test_create_superuser_rejects_non_staff():
    with pytest.raises(ValueError):
        User.objects.create_superuser(email="r@example.com", name="R", password="x", is_staff=False)


def test_signup_logs_in_and_redirects(client):
    resp = client.post(reverse("signup"), SIGNUP)
    assert resp.status_code == 302
    assert resp.url == reverse("wgs:list")
    user = User.objects.get(email="anna@example.com")
    assert user.language == "de"
    assert client.get(reverse("wgs:list")).status_code == 200


def test_signup_ignores_external_next(client):
    resp = client.post(reverse("signup"), {**SIGNUP, "next": "https://evil.example/"})
    assert resp.url == reverse("wgs:list")


def test_signup_rejects_duplicate_email(client, make_user):
    make_user(email="anna@example.com")
    resp = client.post(reverse("signup"), SIGNUP)
    assert resp.status_code == 200
    assert User.objects.filter(email="anna@example.com").count() == 1


def test_logged_in_user_skips_signup(client, make_user):
    client.force_login(make_user())
    resp = client.get(reverse("signup"))
    assert resp.status_code == 302


def test_saved_language_is_used_after_login(client, make_user):
    user = make_user()
    user.language = "de"
    user.save()
    client.force_login(user)
    resp = client.get(reverse("wgs:list"), HTTP_ACCEPT_LANGUAGE="en")
    assert "Abmelden" in resp.content.decode()  # Django's own "Log out" in German


def test_language_switch_is_saved_on_user(client, make_user):
    user = make_user()
    client.force_login(user)
    resp = client.post(reverse("set_language"), {"language": "de", "next": "/wgs/"})
    assert resp.status_code == 302
    user.refresh_from_db()
    assert user.language == "de"


def test_language_switch_ignores_unknown_code(client, make_user):
    user = make_user()
    client.force_login(user)
    client.post(reverse("set_language"), {"language": "xx", "next": "/wgs/"})
    user.refresh_from_db()
    assert user.language == "en"


def test_anonymous_language_switch_works(client):
    resp = client.post(reverse("set_language"), {"language": "de", "next": "/"})
    assert resp.status_code == 302


def test_login_with_email(client, make_user):
    make_user(email="ben@example.com", password="pw-123-abc-xyz")
    resp = client.post(
        reverse("login"), {"username": "ben@example.com", "password": "pw-123-abc-xyz"}
    )
    assert resp.status_code == 302
