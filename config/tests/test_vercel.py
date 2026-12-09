"""Vercel-specific pieces: Blob receipt storage, scheduled-job endpoints,
host detection in settings, and the build step."""

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from django.core.files.base import ContentFile
from django.urls import reverse

from config import blob_storage
from config.blob_storage import VercelBlobStorage

ROOT = Path(__file__).resolve().parents[2]


# --- Blob storage ---------------------------------------------------------------


class FakeBlob:
    """In-memory stand-in for vercel.blob.sync with the same error type."""

    BlobNotFoundError = type("BlobNotFoundError", (Exception,), {})

    def __init__(self):
        self.files = {}

    def put_blob(self, name, data, *, access, content_type=None, allow_overwrite=False):
        assert access == "private"
        self.content_types = {**getattr(self, "content_types", {}), name: content_type}
        if name in self.files and not allow_overwrite:
            raise RuntimeError("exists")
        self.files[name] = data
        return SimpleNamespace(pathname=name)

    def get_blob(self, name, *, access):
        assert access == "private"
        if name not in self.files:
            raise self.BlobNotFoundError(name)
        return SimpleNamespace(body=self.files[name])

    def head_blob(self, name):
        if name not in self.files:
            raise self.BlobNotFoundError(name)
        return SimpleNamespace(size=len(self.files[name]))

    def delete_blob(self, name):
        if name not in self.files:
            raise self.BlobNotFoundError(name)
        del self.files[name]


@pytest.fixture
def fake_blob(monkeypatch):
    fake = FakeBlob()
    monkeypatch.setattr(blob_storage, "blob", fake)
    return fake


def test_blob_storage_roundtrip(fake_blob):
    storage = VercelBlobStorage()
    name = storage.save("receipts/1/abc.png", ContentFile(b"\x89PNGdata", name="abc.png"))
    assert name == "receipts/1/abc.png"
    assert fake_blob.files[name] == b"\x89PNGdata"
    assert storage.exists(name) and storage.size(name) == 8
    with storage.open(name) as f:
        assert f.read() == b"\x89PNGdata"
    storage.delete(name)
    assert not storage.exists(name)
    storage.delete(name)  # deleting twice is fine


def test_blob_storage_missing_file(fake_blob):
    storage = VercelBlobStorage()
    with pytest.raises(FileNotFoundError):
        storage.open("receipts/nope.png")
    with pytest.raises(FileNotFoundError):
        storage.size("receipts/nope.png")


def test_blob_storage_is_private(fake_blob):
    storage = VercelBlobStorage()
    with pytest.raises(NotImplementedError):
        storage.url("receipts/1/abc.png")
    with pytest.raises(ValueError):
        storage.open("receipts/1/abc.png", mode="wb")


@pytest.mark.django_db
def test_receipt_view_serves_from_blob(client, make_wg, fake_blob, settings):
    """End to end: upload a receipt into the (fake) Blob store and read it
    back through the membership-checked view."""
    from expenses import services

    # Django resets its storage objects whenever STORAGES changes (and back afterwards).
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "config.blob_storage.VercelBlobStorage"},
    }
    wg, anna, _ = make_wg()
    expense = services.create_expense(
        wg=wg, actor=anna, payer=anna, description="Bon", amount_cents=100,
        date=date(2026, 12, 1), split_type="equal", split=[anna.pk],
        receipt=ContentFile(b"\x89PNGreceipt", name="bon.png"),
    )
    assert expense.receipt.name in fake_blob.files
    assert fake_blob.content_types[expense.receipt.name] is None  # ContentFile has none
    client.force_login(anna)
    resp = client.get(reverse("expenses:receipt", args=[wg.pk, expense.pk]))
    assert resp.status_code == 200
    assert b"".join(resp.streaming_content) == b"\x89PNGreceipt"


# --- scheduled jobs ---------------------------------------------------------------


@pytest.fixture
def cron(settings):
    settings.CRON_SECRET = "s3cret-token-for-tests"
    return {"HTTP_AUTHORIZATION": "Bearer s3cret-token-for-tests"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name,target",
    [
        ("recurring-expenses", "config.jobs.run_recurring_expenses"),
        ("putzplan-reminders", "config.jobs.send_putzplan_reminders"),
        ("debt-reminders", "config.jobs.send_debt_reminders"),
    ],
)
def test_job_runs_with_secret(client, cron, name, target):
    with mock.patch.dict("config.jobs.JOBS", {name: mock.Mock(return_value={"sent": 1})}):
        resp = client.post(reverse("run-job", args=[name]), **cron)
    assert resp.status_code == 200
    assert json.loads(resp.content) == {"job": name, "result": {"sent": 1}}


@pytest.mark.django_db
def test_job_real_run(client, cron):
    resp = client.post(reverse("run-job", args=["recurring-expenses"]), **cron)
    assert resp.status_code == 200
    assert json.loads(resp.content)["result"] == {
        "created": 0, "already": 0, "not_due": 0, "failed": 0
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "headers",
    [{}, {"HTTP_AUTHORIZATION": "Bearer wrong"}, {"HTTP_AUTHORIZATION": "s3cret-token-for-tests"}],
)
def test_job_rejects_missing_or_wrong_secret(client, cron, headers):
    with mock.patch("config.jobs.JOBS", {"x": mock.Mock()}) as jobs:
        resp = client.post(reverse("run-job", args=["x"]), **headers)
    assert resp.status_code == 404
    jobs["x"].assert_not_called()


@pytest.mark.django_db
def test_job_disabled_without_configured_secret(client, settings):
    settings.CRON_SECRET = ""
    resp = client.post(
        reverse("run-job", args=["recurring-expenses"]), HTTP_AUTHORIZATION="Bearer "
    )
    assert resp.status_code == 404


@pytest.mark.django_db
def test_job_unknown_name_and_get(client, cron):
    assert client.post(reverse("run-job", args=["nope"]), **cron).status_code == 404
    assert client.get(reverse("run-job", args=["recurring-expenses"]), **cron).status_code == 405


# --- settings on Vercel --------------------------------------------------------------


def _settings_in_env(extra):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SECRET_KEY": "x",
        "DATABASE_URL": "sqlite:///unused.db",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_READ_DOT_ENV": "0",  # independent of a developer's local .env
        **extra,
    }
    code = (
        "import django, json; django.setup(); from django.conf import settings as s; "
        "print(json.dumps({'hosts': s.ALLOWED_HOSTS, 'csrf': s.CSRF_TRUSTED_ORIGINS, "
        "'storage': s.STORAGES['default']['BACKEND'], 'site': s.SITE_URL, "
        "'conn': s.DATABASES['default'].get('CONN_MAX_AGE')}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_settings_on_vercel_trust_deployment_hosts():
    s = _settings_in_env({
        "VERCEL": "1",
        "VERCEL_URL": "wg-abc123.vercel.app",
        "VERCEL_PROJECT_PRODUCTION_URL": "wg-manager.vercel.app",
        "BLOB_STORE_ID": "store_123",
    })
    assert "wg-abc123.vercel.app" in s["hosts"] and "wg-manager.vercel.app" in s["hosts"]
    assert "https://wg-manager.vercel.app" in s["csrf"]
    assert s["storage"] == "config.blob_storage.VercelBlobStorage"
    assert s["site"] == "https://wg-manager.vercel.app"
    assert s["conn"] == 0


def test_settings_off_vercel_unchanged():
    s = _settings_in_env({})
    assert s["hosts"] == ["localhost", "127.0.0.1"]
    assert s["storage"] == "django.core.files.storage.FileSystemStorage"
    assert s["site"] == "http://localhost:8000"


# --- build step --------------------------------------------------------------------


def _build(monkeypatch, **env):
    sys.path.insert(0, str(ROOT / "deploy"))
    try:
        import vercel_build
    finally:
        sys.path.pop(0)
    for key in (
        "VERCEL_ENV",
        "DATABASE_URL",
        "DATABASE_URL_UNPOOLED",
        "MIGRATE_ON_PREVIEW",
        "VERCEL_GIT_COMMIT_REF",
        "PRODUCTION_DB_ENDPOINT",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with mock.patch.object(vercel_build.subprocess, "run") as run:
        vercel_build.main()
    return run


def test_build_migrates_in_production(monkeypatch):
    run = _build(monkeypatch, VERCEL_ENV="production", DATABASE_URL="postgres://x")
    assert run.call_args.args[0][-2:] == ["migrate", "--noinput"]


def test_build_migrates_over_unpooled_connection(monkeypatch):
    run = _build(
        monkeypatch,
        VERCEL_ENV="production",
        DATABASE_URL="postgres://pooled",
        DATABASE_URL_UNPOOLED="postgres://direct",
    )
    assert run.call_args.kwargs["env"]["DATABASE_URL"] == "postgres://direct"


BRANCH_DB = "postgres://u:p@ep-branch.eu-central-1.aws.neon.tech/db"
PROD_DB = "postgres://u:p@ep-prod.eu-central-1.aws.neon.tech/db"
SAFE_PREVIEW = dict(
    VERCEL_ENV="preview",
    MIGRATE_ON_PREVIEW="1",
    VERCEL_GIT_COMMIT_REF="feature-x",
    PRODUCTION_DB_ENDPOINT="ep-prod",
    DATABASE_URL=BRANCH_DB,
)


def test_build_skips_preview_unless_asked(monkeypatch):
    asked = dict(SAFE_PREVIEW)
    del asked["MIGRATE_ON_PREVIEW"]
    assert not _build(monkeypatch, **asked).called


def test_preview_migrates_its_own_branch(monkeypatch):
    assert _build(monkeypatch, **SAFE_PREVIEW).called


def test_preview_of_main_never_migrates(monkeypatch, capsys):
    assert not _build(monkeypatch, **{**SAFE_PREVIEW, "VERCEL_GIT_COMMIT_REF": "main"}).called
    assert "production branch" in capsys.readouterr().out


def test_preview_without_git_branch_never_migrates(monkeypatch):
    env = dict(SAFE_PREVIEW)
    del env["VERCEL_GIT_COMMIT_REF"]
    assert not _build(monkeypatch, **env).called


def test_preview_on_production_database_never_migrates(monkeypatch, capsys):
    run = _build(monkeypatch, **{**SAFE_PREVIEW, "DATABASE_URL": PROD_DB})
    assert not run.called
    assert "production database" in capsys.readouterr().out


def test_preview_on_pooled_production_database_never_migrates(monkeypatch):
    pooled = "postgres://u:p@ep-prod-pooler.eu-central-1.aws.neon.tech/db"
    assert not _build(monkeypatch, **{**SAFE_PREVIEW, "DATABASE_URL": pooled}).called


def test_preview_without_known_production_endpoint_never_migrates(monkeypatch):
    env = dict(SAFE_PREVIEW)
    del env["PRODUCTION_DB_ENDPOINT"]
    assert not _build(monkeypatch, **env).called


def test_build_skips_without_database(monkeypatch):
    assert not _build(monkeypatch, VERCEL_ENV="production").called


def test_build_logs_which_database_it_migrates(monkeypatch, capsys):
    _build(
        monkeypatch,
        VERCEL_ENV="preview",
        MIGRATE_ON_PREVIEW="1",
        VERCEL_GIT_COMMIT_REF="feature-x",
        PRODUCTION_DB_ENDPOINT="ep-prod",
        DATABASE_URL="postgres://user:s3cret@ep-cool-pooler.eu-central-1.aws.neon.tech/db",
        DATABASE_URL_UNPOOLED="postgres://user:s3cret@ep-cool.eu-central-1.aws.neon.tech/db",
    )
    out = capsys.readouterr().out
    assert "database endpoint: ep-cool" in out
    assert "s3cret" not in out
    assert "user" not in out.replace("vercel_build", "")


def test_skipped_preview_still_names_its_database(monkeypatch, capsys):
    run = _build(
        monkeypatch,
        VERCEL_ENV="preview",
        DATABASE_URL="postgres://user:s3cret@ep-branch-pooler.eu-central-1.aws.neon.tech/db",
        DATABASE_URL_UNPOOLED="postgres://user:s3cret@ep-branch.eu-central-1.aws.neon.tech/db",
    )
    out = capsys.readouterr().out
    assert not run.called
    assert "database endpoint: ep-branch" in out
    assert "skipping migrations" in out
    assert "s3cret" not in out
