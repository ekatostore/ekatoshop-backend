"""
Twilio Programmable Messaging - SMS outside Ghana (Sailup covers Ghana; apps/common/sms.py
picks the provider). Sends through a Messaging Service (TWILIO_MESSAGING_SERVICE_SID, which
holds the "Ekatostore" sender name and/or a number), or a single TWILIO_FROM_NUMBER.
Delivery reports come back to TWILIO_STATUS_CALLBACK_URL, signed with the auth token.
"""
import base64
import hashlib
import hmac
import logging
import time

import requests
from django.conf import settings

logger = logging.getLogger("ekatostore.sms")

API = "https://api.twilio.com/2010-04-01"
RETRY_STATUSES = {429, 500, 502, 503}
ACCOUNT_STATUSES = {401, 403}
# Twilio error codes that mean the ACCOUNT needs attention (not this one number):
# 20003 auth, 21408 country not enabled in Geo permissions, 21606/21659 bad sender,
# 21703/21704 Messaging Service problems, 30002 account suspended, 30007 filtered as spam.
ACCOUNT_CODES = {20003, 21408, 21606, 21659, 21703, 21704, 30002}


class TwilioError(Exception):
    def __init__(self, message, *, status=None, code=None, retryable=False):
        super().__init__(message)
        self.status, self.code, self.retryable = status, code, retryable

    @property
    def account_problem(self) -> bool:
        return self.status in ACCOUNT_STATUSES or self.code in ACCOUNT_CODES


def configured() -> bool:
    return bool(getattr(settings, "TWILIO_ACCOUNT_SID", "") and getattr(settings, "TWILIO_AUTH_TOKEN", "")
                and (getattr(settings, "TWILIO_MESSAGING_SERVICE_SID", "") or getattr(settings, "TWILIO_FROM_NUMBER", "")))


def send_sms(*, to, body, timeout=10, max_attempts=3) -> dict:
    """{"id": "SM...", "status": "queued" | ...}. Retries only when Twilio was never reached
    (or said "try again") - a timeout after sending is NOT retried, so codes aren't doubled."""
    if not configured():
        raise TwilioError("Twilio isn't configured (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / sender)")
    sid, token = settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN
    data = {"To": to, "Body": body}
    if getattr(settings, "TWILIO_MESSAGING_SERVICE_SID", ""):
        data["MessagingServiceSid"] = settings.TWILIO_MESSAGING_SERVICE_SID
    else:
        data["From"] = settings.TWILIO_FROM_NUMBER
    callback = getattr(settings, "TWILIO_STATUS_CALLBACK_URL", "")
    if callback:
        data["StatusCallback"] = callback
    url = f"{API}/Accounts/{sid}/Messages.json"
    for attempt in range(1, max_attempts + 1):
        wait = 0.0
        try:
            r = requests.post(url, data=data, auth=(sid, token), timeout=timeout,
                              headers={"Accept": "application/json", "User-Agent": "ekatostore-backend"})
        except requests.exceptions.ConnectionError as exc:
            err = TwilioError(f"Twilio unreachable: {exc}", retryable=True)
        except requests.exceptions.Timeout as exc:
            raise TwilioError(f"Twilio did not answer in time: {exc}") from exc
        else:
            try:
                j = r.json() or {}
            except ValueError:
                j = {}
            if r.status_code < 300:
                return {"id": j.get("sid", ""), "status": j.get("status", "queued")}
            code = j.get("code")
            err = TwilioError(f"Twilio {r.status_code} ({code}): {j.get('message') or r.text[:200]}",
                              status=r.status_code, code=code, retryable=r.status_code in RETRY_STATUSES)
            try:
                wait = float(r.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0.0
        if not err.retryable or attempt == max_attempts:
            logger.warning("Twilio send failed (attempt %s): %s", attempt, err)
            raise err
        time.sleep(min(max(wait, 0.5 * 2 ** (attempt - 1)), 5.0))
    raise TwilioError("unreachable")  # pragma: no cover


def valid_signature(url: str, params: dict, signature: str, token: str) -> bool:
    """X-Twilio-Signature: base64(HMAC-SHA1(token, url + each sorted key+value))."""
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    expected = base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(expected, signature or "")
