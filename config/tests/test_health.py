from unittest import mock

import pytest
from django.db import OperationalError

pytestmark = pytest.mark.django_db


def test_healthz_ok(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.content == b"ok"
    assert "no-cache" in resp["Cache-Control"]


def test_healthz_reports_database_down(client):
    with mock.patch("config.health.connection.cursor", side_effect=OperationalError):
        resp = client.get("/healthz")
    assert resp.status_code == 503
