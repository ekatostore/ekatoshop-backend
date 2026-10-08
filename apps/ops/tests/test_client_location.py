"""Client IP through trusted proxies, IP location, device labels, session control."""
import pytest
from django.test import RequestFactory, override_settings

from apps.accounts import clientinfo
from apps.accounts.models import StaffLoginAttempt, StaffSession

pytestmark = pytest.mark.django_db
rf = RequestFactory()


class _FakeReader:
    DB = {"41.66.200.12": {"city": {"names": {"en": "Accra"}},
                           "subdivisions": [{"names": {"en": "Greater Accra"}}],
                           "country": {"iso_code": "GH", "names": {"en": "Ghana"}}},
          "102.176.1.1": {"city": {"names": {"en": "Kumasi"}},
                          "country": {"iso_code": "GH", "names": {"en": "Ghana"}}},
          "81.2.69.160": {"city": {"names": {"en": "London"}},
                          "country": {"iso_code": "GB", "names": {"en": "United Kingdom"}}}}

    def get(self, ip):
        return self.DB.get(ip)


class _FakeNetworks:
    """The network (ASN) database - faked too, so results don't depend on a downloaded file."""
    DB = {"41.66.200.12": {"autonomous_system_organization": "Vodafone Ghana"},
          "102.176.1.1": {"autonomous_system_organization": "SCANCOM PLC"},
          "81.2.69.160": {"autonomous_system_organization": "British Telecommunications PLC"}}

    def get(self, ip):
        return self.DB.get(ip)


@pytest.fixture(autouse=True)
def fake_geo(monkeypatch):
    clientinfo._trusted_networks.cache_clear()
    monkeypatch.setattr(clientinfo, "_reader", lambda: _FakeReader())
    monkeypatch.setattr(clientinfo, "_asn_reader", lambda: _FakeNetworks())
    yield
    clientinfo._trusted_networks.cache_clear()


@override_settings(TRUSTED_PROXY_IPS=["10.0.0.0/8"])
def test_client_ip_only_trusts_listed_proxies():
    clientinfo._trusted_networks.cache_clear()
    via_bff = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="41.66.200.12, 10.0.0.9",
                     HTTP_X_FORWARDED_USER_AGENT="Mozilla/5.0 (Windows NT 10.0) Chrome/128.0",
                     HTTP_USER_AGENT="node")
    assert clientinfo.client_ip(via_bff) == "41.66.200.12"
    assert "Chrome" in clientinfo.client_user_agent(via_bff)
    spoof = rf.get("/", REMOTE_ADDR="81.2.69.160", HTTP_X_FORWARDED_FOR="41.66.200.12",
                   HTTP_X_FORWARDED_USER_AGENT="fake")
    assert clientinfo.client_ip(spoof) == "81.2.69.160"          # header ignored
    assert clientinfo.client_user_agent(spoof) == ""


def test_locate_and_device():
    # Country + network, never the (often wrong) town.
    assert clientinfo.locate("41.66.200.12")["label"] == "Ghana · Telecel"
    assert clientinfo.locate("192.168.1.4")["label"] == "Local network"
    assert clientinfo.locate("8.8.4.4") is None
    app = clientinfo.describe_device("EkatostoreOps/1.4.0 (Android 14; SM-A155F)")
    assert app["type"] == "app" and "SM-A155F" in app["label"]
    legacy = clientinfo.describe_device("EkatoshopOps/1.3.9 (Android 13; SM-A145F)")
    assert legacy["type"] == "app" and "Ekatostore Ops" in legacy["label"]   # old app builds
    web = clientinfo.describe_device(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36")
    assert "Chrome" in web["label"] and web["type"] == "desktop"


def test_sessions_list_location_and_admin_revoke(api, owner, staff_factory):
    from apps.accounts.auth import create_staff_session
    sup = staff_factory("sup9@e.test", "Support")
    req = rf.get("/", REMOTE_ADDR="41.66.200.12",
                 HTTP_USER_AGENT="Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
                                 "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 "
                                 "Mobile/15E148 Safari/604.1")
    create_staff_session(sup, req)
    sess = StaffSession.objects.get(staff=sup)
    assert sess.location == "Ghana · Telecel" and sess.country_code == "GH"
    api.force_authenticate(user=owner)
    rows = api.get(f"/api/v1/auth/staff/users/{sup.id}/sessions/").data
    assert rows[0]["location"] == "Ghana · Telecel" and rows[0]["device_info"]["type"] == "mobile"
    r = api.delete(f"/api/v1/auth/staff/users/{sup.id}/sessions/{sess.id}/")
    assert r.status_code == 204
    sess.refresh_from_db()
    assert sess.revoked_at is not None
    create_staff_session(sup, req)
    assert api.post(f"/api/v1/auth/staff/users/{sup.id}/sessions/revoke-all/").data["revoked"] == 1


def test_non_owner_cannot_sign_out_owner(api, owner, staff_factory):
    from apps.accounts.models import Role
    admin_role = Role.objects.create(name="Admin (no money)")
    from apps.accounts.views_roles import _apply_matrix
    _apply_matrix(admin_role, {"settings_admin": {"view": True, "edit": True}})
    admin = staff_factory("adm@e.test", "Admin (no money)")
    api.force_authenticate(user=admin)
    assert api.post(f"/api/v1/auth/staff/users/{owner.id}/sessions/revoke-all/").status_code == 403


def test_new_country_triggers_sign_in_alert(owner):
    from django.core import mail

    from apps.accounts import security
    mail.outbox.clear()
    ua = "Mozilla/5.0 (Windows NT 10.0) Chrome/128.0"
    for ip in ("41.66.200.12", "102.176.1.1", "81.2.69.160"):
        security.record_attempt(rf.get("/", REMOTE_ADDR=ip, HTTP_USER_AGENT=ua), staff=owner,
                                method="password", result="success")
    # 1st: nothing to compare; 2nd: same device, same country (GH) -> quiet; 3rd: GB -> alert
    assert len(mail.outbox) == 1 and "United Kingdom · British Telecommunications" in mail.outbox[0].body
    assert StaffLoginAttempt.objects.filter(staff=owner, country_code="GB").exists()
