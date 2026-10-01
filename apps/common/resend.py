"""
Resend (https://resend.com) - the one place the backend talks to the email API.

send_email() posts to POST /emails and returns Resend's email id. It:
  • sends an Idempotency-Key when given one, so a retried job never sends twice
    (Resend keeps keys for 24 hours, max 256 chars);
  • retries rate limits (429, waiting `retry-after`) and Resend-side errors (5xx)
    a few times - but never quota errors (daily/monthly_quota_exceeded), which
    won't clear by waiting;
  • raises ResendError with the HTTP status and Resend's error `name`.

verify_webhook() checks a webhook's Svix signature (HMAC-SHA256 over
"<svix-id>.<svix-timestamp>.<raw body>", keyed with the base64 part of the
whsec_ secret; any one of the space-separated v1 signatures may match) and a
5-minute timestamp window, then returns the parsed event.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import time

import requests
from django.conf import settings

logger = logging.getLogger("ekatostore.email")

QUOTA_ERRORS = {"daily_quota_exceeded", "monthly_quota_exceeded"}
_TAG_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")


class ResendError(Exception):
    def __init__(self, message, *, status=None, code=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable


class ResendNotConfigured(ResendError):
    pass


class WebhookError(Exception):
    pass


def configured() -> bool:
    return bool(getattr(settings, "RESEND_API_KEY", ""))


def _list(v):
    if not v:
        return None
    return [v] if isinstance(v, str) else [x for x in v if x]


def _tag(v) -> str:
    # Tag names/values: ASCII letters, digits, _ and - only, max 256.
    return _TAG_UNSAFE.sub("_", str(v))[:256] or "_"


def send_email(*, to, subject, html=None, text=None, from_email=None, reply_to=None, cc=None,
               bcc=None, attachments=None, tags=None, headers=None, idempotency_key=None,
               timeout=15, max_attempts=3) -> str:
    """Send one email; returns Resend's id. `attachments`: (filename, bytes, content_type)."""
    key = getattr(settings, "RESEND_API_KEY", "")
    if not key:
        raise ResendNotConfigured("RESEND_API_KEY is not set")
    payload = {"from": from_email or settings.DEFAULT_FROM_EMAIL, "to": _list(to), "subject": subject}
    if html:
        payload["html"] = html
    if text is not None:
        payload["text"] = text
    for field, value in (("cc", cc), ("bcc", bcc), ("reply_to", reply_to)):
        if _list(value):
            payload[field] = _list(value)
    if headers:
        payload["headers"] = {str(k): str(v) for k, v in headers.items()}
    if attachments:
        payload["attachments"] = [
            {"filename": name, "content": base64.b64encode(data).decode("ascii"),
             **({"content_type": ctype} if ctype else {})}
            for name, data, ctype in attachments
        ]
    if tags:
        payload["tags"] = [{"name": _tag(k), "value": _tag(v)} for k, v in tags.items()]

    req_headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                   "User-Agent": "ekatostore-backend"}
    if idempotency_key:
        req_headers["Idempotency-Key"] = str(idempotency_key)[:256]
    url = f"{getattr(settings, 'RESEND_API_BASE', 'https://api.resend.com').rstrip('/')}/emails"

    for attempt in range(1, max_attempts + 1):
        wait = 0.0
        try:
            r = requests.post(url, json=payload, headers=req_headers, timeout=timeout)
        except requests.RequestException as exc:
            err = ResendError(f"Resend unreachable: {exc}", retryable=True)
        else:
            if r.status_code < 300:
                return (r.json() or {}).get("id", "")
            try:
                body = r.json() or {}
            except ValueError:
                body = {}
            code = body.get("name") or body.get("type")
            retryable = (r.status_code == 429 and code not in QUOTA_ERRORS) or r.status_code >= 500
            err = ResendError(f"Resend {r.status_code} {code or ''}: {body.get('message') or r.text[:200]}".strip(),
                              status=r.status_code, code=code, retryable=retryable)
            try:
                wait = float(r.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0.0
        if not err.retryable or attempt == max_attempts:
            logger.warning("Resend send failed (%s): %s", attempt, err)
            raise err
        time.sleep(min(max(wait, 0.5 * 2 ** (attempt - 1)), 5.0))
    raise ResendError("unreachable")  # pragma: no cover


def verify_webhook(raw: bytes, headers, secret: str, *, tolerance=300, now=None) -> dict:
    """Verify a Resend (Svix) webhook and return the parsed event; raises WebhookError."""
    msg_id = headers.get("svix-id") or headers.get("webhook-id")
    stamp = headers.get("svix-timestamp") or headers.get("webhook-timestamp")
    sig_header = headers.get("svix-signature") or headers.get("webhook-signature")
    if not (secret and msg_id and stamp and sig_header):
        raise WebhookError("missing signature headers or secret")
    try:
        ts = int(stamp)
    except ValueError as exc:
        raise WebhookError("bad timestamp") from exc
    if abs((now or time.time()) - ts) > tolerance:
        raise WebhookError("timestamp outside the allowed window")
    try:
        key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    except (ValueError, IndexError) as exc:
        raise WebhookError("malformed secret") from exc
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + raw, hashlib.sha256).digest()).decode()
    for part in sig_header.split():
        version, _, sig = part.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            try:
                return json.loads(raw)
            except ValueError as exc:
                raise WebhookError("body is not JSON") from exc
    raise WebhookError("signature mismatch")
