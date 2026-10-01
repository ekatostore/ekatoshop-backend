"""
Sailup (https://sailup.io) - the backend's SMS provider.

send_sms() posts to POST /v1/sms/ and returns Sailup's message: {id, status,
delivery_status, quantity, ...}. Sailup has no idempotency key, so we only
retry when the message was certainly NOT accepted - a connection that never
reached Sailup, 429 (rate limit), 502/503. A read timeout or a 500 may mean the
message is already queued, so those fail at once rather than risk sending a
sign-in code twice (the customer's "Resend code" covers that case).

verify_webhook() checks X-Sailup-Signature: "sha256=" + hex HMAC-SHA256 of
"<X-Sailup-Timestamp>.<raw body>" with the webhook secret.
"""
import hashlib
import hmac
import json
import logging
import time

import requests
from django.conf import settings

logger = logging.getLogger("ekatostore.sms")

RETRY_STATUSES = {429, 502, 503}
# Problems with the account itself (not one message): worth alerting Ops about.
ACCOUNT_STATUSES = {401, 402, 403}


class SailupError(Exception):
    def __init__(self, message, *, status=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable

    @property
    def account_problem(self) -> bool:
        return self.status in ACCOUNT_STATUSES


class WebhookError(Exception):
    pass


def configured() -> bool:
    return bool(getattr(settings, "SAILUP_API_KEY", ""))


def _e164(number: str) -> str:
    """Our numbers are stored E.164 ("+233..."); Sailup also accepts local ("024...")."""
    n = str(number or "").strip().replace(" ", "")
    if n.startswith("233") and not n.startswith("+"):
        n = "+" + n
    return n


def send_sms(*, to, body, sender=None, timeout=10, max_attempts=3) -> dict:
    key = getattr(settings, "SAILUP_API_KEY", "")
    if not key:
        raise SailupError("SAILUP_API_KEY is not set")
    recipients = [_e164(t) for t in ([to] if isinstance(to, str) else to) if t]
    payload = {"from": sender or getattr(settings, "SAILUP_SENDER_ID", "") or "Ekatostore",
               "to": recipients, "body": body}
    url = f"{getattr(settings, 'SAILUP_API_BASE', 'https://api.sailup.io/v1').rstrip('/')}/sms/"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "Accept": "application/json", "User-Agent": "ekatostore-backend"}

    for attempt in range(1, max_attempts + 1):
        wait = 0.0
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.exceptions.ConnectionError as exc:
            # Never reached Sailup (includes connect timeouts): safe to retry.
            err = SailupError(f"Sailup unreachable: {exc}", retryable=True)
        except requests.exceptions.Timeout as exc:
            # Sent, but no answer: Sailup may have queued it. Don't risk a duplicate.
            raise SailupError(f"Sailup did not answer in time: {exc}") from exc
        else:
            if r.status_code < 300:
                try:
                    return r.json() or {}
                except ValueError:
                    return {}
            try:
                body_json = r.json() or {}
            except ValueError:
                body_json = {}
            detail = body_json.get("detail") or body_json.get("message") or r.text[:200]
            err = SailupError(f"Sailup {r.status_code}: {detail}", status=r.status_code,
                              retryable=r.status_code in RETRY_STATUSES)
            try:
                wait = float(r.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0.0
        if not err.retryable or attempt == max_attempts:
            logger.warning("Sailup send failed (attempt %s): %s", attempt, err)
            raise err
        time.sleep(min(max(wait, 0.5 * 2 ** (attempt - 1)), 5.0))
    raise SailupError("unreachable")  # pragma: no cover


def verify_webhook(raw: bytes, headers, secret: str, *, tolerance=6 * 3600, now=None) -> dict:
    """
    Verify a Sailup webhook and return the parsed event; raises WebhookError.
    `tolerance` is generous (6 h): Sailup retries failed deliveries with backoff
    and doesn't say whether a retry is re-signed, so repeats are stopped by the
    X-Sailup-Delivery-Id check in the view, not by a tight clock window.
    """
    stamp = headers.get("X-Sailup-Timestamp") or headers.get("x-sailup-timestamp")
    sig = headers.get("X-Sailup-Signature") or headers.get("x-sailup-signature") or ""
    if not (secret and stamp and sig.startswith("sha256=")):
        raise WebhookError("missing signature headers or secret")
    try:
        ts = int(stamp)
    except ValueError as exc:
        raise WebhookError("bad timestamp") from exc
    if abs((now or time.time()) - ts) > tolerance:
        raise WebhookError("timestamp outside the allowed window")
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig[len("sha256="):], expected):
        raise WebhookError("signature mismatch")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise WebhookError("body is not JSON") from exc
