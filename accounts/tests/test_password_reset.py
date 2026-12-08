"""The password reset and change pages use the app's own design and texts."""

import re

import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db

ADMIN_LOOK = "Django administration"


def link_from(mail):
    return re.search(r"https?://[^/\s]+(/accounts/reset/\S+)", mail.body).group(1)


def test_login_page_links_to_reset(client):
    page = client.get(reverse("login")).content.decode()
    assert reverse("password_reset") in page and "Forgot your password?" in page


def test_full_reset_flow(client, make_user, mailoutbox):
    user = make_user(name="Anna", email="anna@example.com", password="old-pass-1234")

    page = client.get(reverse("password_reset")).content.decode()
    assert "Forgot your password?" in page and "WG Manager" in page
    assert ADMIN_LOOK not in page

    resp = client.post(reverse("password_reset"), {"email": "anna@example.com"})
    assert resp.status_code == 302
    done = client.get(resp.url).content.decode()
    assert "Check your inbox" in done and ADMIN_LOOK not in done

    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.subject == "Your new WG Manager password"
    assert mail.to == ["anna@example.com"]
    assert "Hi Anna," in mail.body and "&#x27;" not in mail.body  # plain text, not escaped

    resp = client.get(link_from(mail))  # Django swaps the token for a session one
    assert resp.status_code == 302
    form_page = client.get(resp.url).content.decode()
    assert "Choose a new password" in form_page and ADMIN_LOOK not in form_page

    resp = client.post(resp.url, {
        "new_password1": "a-new-pass-5678", "new_password2": "a-new-pass-5678",
    })
    assert resp.status_code == 302
    complete = client.get(resp.url).content.decode()
    assert "Password changed" in complete and ADMIN_LOOK not in complete
    user.refresh_from_db()
    assert user.check_password("a-new-pass-5678")


def test_unknown_address_looks_the_same(client, mailoutbox):
    resp = client.post(reverse("password_reset"), {"email": "nobody@example.com"})
    assert resp.status_code == 302  # no hint whether the account exists
    assert mailoutbox == []


def test_used_or_broken_link(client):
    url = reverse("password_reset_confirm", args=["MQ", "set-password"])
    page = client.get(url).content.decode()
    assert "This link doesn't work any more" in page
    assert reverse("password_reset") in page


def test_reset_mail_in_german(client, make_user, mailoutbox):
    make_user(name="Anna", email="anna@example.com")
    client.post(
        reverse("password_reset"), {"email": "anna@example.com"}, HTTP_ACCEPT_LANGUAGE="de"
    )
    assert mailoutbox[0].subject == "Dein neues WG-Manager-Passwort"
    assert "Hallo Anna," in mailoutbox[0].body


def test_change_password_pages(client, make_user):
    user = make_user(password="old-pass-1234")
    client.force_login(user)
    page = client.get(reverse("password_change")).content.decode()
    assert "Change password" in page and ADMIN_LOOK not in page
    resp = client.post(reverse("password_change"), {
        "old_password": "old-pass-1234",
        "new_password1": "a-new-pass-5678",
        "new_password2": "a-new-pass-5678",
    })
    done = client.get(resp.url).content.decode()
    assert "Password changed" in done and ADMIN_LOOK not in done
