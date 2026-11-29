import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from wgs.models import Membership


@pytest.fixture(autouse=True)
def _media_in_tmp(settings, tmp_path):
    """Uploaded receipts go to a temporary folder, never the real media dir."""
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def flat(make_wg):
    """A WG with three people: admin Anna plus Ben and Cem."""
    wg, anna, (ben, cem) = make_wg(name="Altbau", members=2)
    anna.name, ben.name, cem.name = "Anna", "Ben", "Cem"
    for u in (anna, ben, cem):
        u.save(update_fields=["name"])
    return wg, anna, ben, cem


@pytest.fixture
def receipt_file():
    def _make(name="bon.png", size=100, content_type="image/png"):
        return SimpleUploadedFile(name, b"\x89PNG" + b"0" * size, content_type=content_type)

    return _make


def membership(user, wg):
    return Membership.objects.active().get(user=user, wg=wg)
