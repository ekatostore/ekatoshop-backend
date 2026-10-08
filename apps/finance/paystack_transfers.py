"""Paystack Transfers client (owned wrapper). Network isolated for test mocking."""
import httpx
from django.conf import settings


def _headers():
    return {"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json"}


def create_transfer_recipient(*, name, account_number, bank_code, rtype="mobile_money",
                              currency="GHS"):
    body = {"type": rtype, "name": name, "account_number": account_number,
            "bank_code": bank_code, "currency": currency}
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/transferrecipient",
                      json=body, headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]["recipient_code"]


def initiate_transfer(*, recipient_code, amount_pesewas, reason, reference):
    body = {"source": "balance", "recipient": recipient_code,
            "amount": amount_pesewas, "reason": reason, "reference": reference}
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/transfer",
                      json=body, headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]



def create_refund(*, transaction_reference, amount_pesewas):
    """Refund (part of) a Paystack transaction back to the card / wallet that paid."""
    resp = httpx.post(f"{settings.PAYSTACK_BASE_URL}/refund",
                      json={"transaction": transaction_reference, "amount": amount_pesewas},
                      headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]


def fetch_refund(refund_id):
    """GET /refund/:id -> {"status": "pending" | "processing" | "processed" | "failed", ...}."""
    resp = httpx.get(f"{settings.PAYSTACK_BASE_URL}/refund/{refund_id}", headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]


def verify_transfer(reference):
    """GET /transfer/verify/:reference -> {"status": "success" | "failed" | "reversed" | "pending" ...}."""
    resp = httpx.get(f"{settings.PAYSTACK_BASE_URL}/transfer/verify/{reference}", headers=_headers(), timeout=20)
    resp.raise_for_status()
    return resp.json()["data"]


def ghs_balance():
    """The Paystack balance in GHS (cedis), or None if Paystack doesn't report one."""
    from decimal import Decimal
    resp = httpx.get(f"{settings.PAYSTACK_BASE_URL}/balance", headers=_headers(), timeout=20)
    resp.raise_for_status()
    for row in resp.json().get("data") or []:
        if row.get("currency") == "GHS":
            return Decimal(row.get("balance", 0)) / 100
    return None
