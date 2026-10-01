"""Cloudinary signed direct-upload endpoint."""
import hashlib

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser

pytestmark = pytest.mark.django_db
URL = "/api/v1/platform/uploads/sign/"
CREDS = dict(CLOUDINARY_CLOUD_NAME="demo", CLOUDINARY_API_KEY="123",
             CLOUDINARY_API_SECRET="s3cr3t", CLOUDINARY_UPLOAD_FOLDER="ekatostore")


def _staff():
    return StaffUser.objects.create_user(email="o@e.test", full_name="O",
                                         password="pw-xxxxxxxxxx",
                                         role=Role.objects.get(name="Owner"))


@override_settings(**CREDS)
def test_sign_returns_valid_signature():
    api = APIClient()
    api.force_authenticate(user=_staff())
    r = api.post(URL, {"folder": "campaigns"}, format="json")
    assert r.status_code == 200
    d = r.data
    assert d["cloud_name"] == "demo" and d["api_key"] == "123"
    assert d["folder"] == "ekatostore/campaigns"           # base + sub
    assert d["upload_url"] == "https://api.cloudinary.com/v1_1/demo/image/upload"
    expected = hashlib.sha1(
        f"folder={d['folder']}&timestamp={d['timestamp']}s3cr3t".encode()).hexdigest()
    assert d["signature"] == expected


@override_settings(**CREDS)
def test_folder_defaults_to_misc():
    api = APIClient()
    api.force_authenticate(user=_staff())
    r = api.post(URL, {}, format="json")
    assert r.status_code == 200 and r.data["folder"] == "ekatostore/misc"


@override_settings(CLOUDINARY_CLOUD_NAME="", CLOUDINARY_API_KEY="",
                   CLOUDINARY_API_SECRET="", CLOUDINARY_UPLOAD_FOLDER="ekatostore")
def test_unconfigured_returns_503():
    api = APIClient()
    api.force_authenticate(user=_staff())
    r = api.post(URL, {"folder": "products"}, format="json")
    assert r.status_code == 503 and r.data["code"] == "storage_unconfigured"


def test_requires_staff_auth():
    assert APIClient().post(URL, {"folder": "misc"}, format="json").status_code in (401, 403)
