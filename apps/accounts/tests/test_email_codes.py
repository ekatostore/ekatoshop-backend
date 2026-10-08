"""Countries we can't text (e.g. US, CA while toll-free isn't approved) verify by EMAIL:
Ops -> Notifications -> "Countries that verify by email". Sign-up then needs an email,
every code for that number is emailed, and the account records verified_via="email"."""
import re

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.accounts.models import Customer
from apps.platform.models import Setting

US = "+12124567890"          # a valid New York number
SIGNUP = "/api/v1/auth/customer/signup/"


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def us_by_email(db, monkeypatch):
    Setting.objects.update_or_create(group="notifications", defaults={"payload": {"email_code_countries": "US,CA"}})
    texts = []
    monkeypatch.setattr("apps.accounts.notifications.send_sms", lambda to, msg: texts.append(to))
    mail.outbox.clear()
    return texts


def _code():
    return re.search(r"\b(\d{6})\b", mail.outbox[-1].subject).group(1)


def test_start_says_signup_needs_an_email(api, us_by_email):
    r = api.post("/api/v1/auth/customer/start/", {"phone": US}, format="json")
    assert r.status_code == 200 and r.json()["action"] == "signup" and r.json()["email_required"] is True


def test_signup_without_email_is_refused(api, us_by_email):
    r = api.post(SIGNUP, {"accepted_terms": True, "full_name": "Kofi", "phone": US}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "email_required"


def test_signup_code_goes_by_email_and_verifies_the_account(api, us_by_email):
    r = api.post(SIGNUP, {"accepted_terms": True, "full_name": "Kofi", "phone": US,
                          "email": "kofi@example.com", "password": "Customer-pw-123"}, format="json")
    assert r.status_code == 201, r.json()                                # shows the reason if not
    assert r.json()["code_channel"] == "email" and "@" in r.json()["sent_to"]
    assert us_by_email == [] and len(mail.outbox) == 1                     # emailed, not texted
    v = api.post("/api/v1/auth/customer/verify-phone/", {"phone": US, "code": _code()}, format="json")
    assert v.status_code == 200
    c = Customer.objects.get(phone=US)
    assert c.phone_verified and c.email_verified and c.verified_via == "email"
    assert not c.momo_payout_number                                      # a US number isn't MoMo


def test_sign_in_codes_for_that_account_are_emailed_too(api, us_by_email):
    Customer.objects.create_customer(phone=US, full_name="Kofi", email="kofi@example.com", phone_verified=True)
    r = api.post("/api/v1/auth/customer/start/", {"phone": US}, format="json")
    assert r.status_code == 200 and r.json()["action"] == "login" and r.json()["code_channel"] == "email"
    assert us_by_email == [] and "code" in mail.outbox[-1].subject.lower()


def test_countries_on_neither_list_are_refused(api, us_by_email):
    r = api.post("/api/v1/auth/customer/start/", {"phone": "+4915112345678"}, format="json")   # Germany
    assert r.status_code == 400 and r.json()["code"] == "unsupported_country"


def test_ghana_still_texts(api, us_by_email):
    api.post(SIGNUP, {"accepted_terms": True, "full_name": "Ama", "phone": "0245517789"}, format="json")
    assert us_by_email == ["+233245517789"] and not mail.outbox


def test_shop_config_lists_email_code_countries(api, us_by_email):
    from django.core.cache import cache
    cache.clear()
    assert api.get("/api/v1/shop/config/").json()["email_code_countries"] == ["US", "CA"]
