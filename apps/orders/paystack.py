"""
Thin Paystack client (owned wrapper, not the SDK - auditable + we control
retries/idempotency). Network calls are isolated here so tests monkeypatch them.
"""
import hashlib
import hmac

import httpx
from django.conf import settings


def _headers():
    return {"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json"}


def initialize_transaction(*, email, amount_pesewas, reference, channel=None, metadata=None):
    """Create a Paystack transaction. Returns the `data` dict (authorization_url,
    access_code, reference)."""
    body = {"email": email, "amount": amount_pesewas, "reference": reference,
            "currency": "GHS", "metadata": metadata or {}}
    if channel:
        body["channels"] = [channel]
    if settings.PAYSTACK_CALLBACK_URL:
        body["callback_url"] = settings.PAYSTACK_CALLBACK_URL
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/transaction/initialize",
                      json=body, headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]


def verify_transaction(reference):
    resp = httpx.get(f"{settings.PAYSTACK_BASE_URL}/transaction/verify/{reference}",
                     headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]


def verify_signature(raw_body: bytes, signature: str) -> bool:
    """Paystack signs webhooks with HMAC-SHA512 of the raw body using the secret key."""
    if not signature or not settings.PAYSTACK_SECRET_KEY:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body,
                        hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)



# ---------------------------------------------------------------- Charge API
def _charge(body):
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/charge", json=body, headers=_headers(),
                      timeout=30)
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 and not data.get("data"):
        raise PaystackError(data.get("message") or f"Paystack error {resp.status_code}")
    return data.get("data") or {}


class PaystackError(Exception):
    pass


def charge_mobile_money(*, email, amount_pesewas, reference, phone, provider, metadata=None):
    """In-app MoMo prompt. provider: mtn | vod (Telecel) | atl (AirtelTigo)."""
    return _charge({"email": email, "amount": amount_pesewas, "currency": "GHS",
                    "reference": reference, "metadata": metadata or {},
                    "mobile_money": {"phone": phone, "provider": provider}})


def charge_bank_transfer(*, email, amount_pesewas, reference, expires_at_iso, metadata=None):
    """Paystack Pay with Transfer: a temporary account for this exact amount."""
    return _charge({"email": email, "amount": amount_pesewas, "currency": "GHS",
                    "reference": reference, "metadata": metadata or {},
                    "bank_transfer": {"account_expires_at": expires_at_iso}})


def charge_authorization(*, email, amount_pesewas, reference, authorization_code,
                         metadata=None):
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/transaction/charge_authorization",
                      json={"email": email, "amount": amount_pesewas, "currency": "GHS",
                            "reference": reference, "authorization_code": authorization_code,
                            "metadata": metadata or {}},
                      headers=_headers(), timeout=30)
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 and not data.get("data"):
        raise PaystackError(data.get("message") or f"Paystack error {resp.status_code}")
    return data.get("data") or {}


def submit_otp(*, otp, reference):
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/charge/submit_otp",
                      json={"otp": otp, "reference": reference}, headers=_headers(), timeout=30)
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 and not data.get("data"):
        raise PaystackError(data.get("message") or f"Paystack error {resp.status_code}")
    return data.get("data") or {}
