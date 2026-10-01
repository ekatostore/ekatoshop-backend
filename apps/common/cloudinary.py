"""
Cloudinary signed direct-upload helper.

The backend never touches image bytes: it signs a short-lived upload request,
the client POSTs the file straight to Cloudinary, and the returned `secure_url`
is stored on CampaignImage / ProductMedia. Owned wrapper (no SDK) so the
signature is auditable and dependency-free - mirrors the Paystack client.
"""
import hashlib
import time

from django.conf import settings


class CloudinaryNotConfigured(RuntimeError):
    """Raised when Cloudinary credentials are missing from settings."""


def _sign(params: dict, secret: str) -> str:
    """Cloudinary signature: sorted `k=v` joined by '&', secret appended, SHA-1."""
    items = sorted((k, v) for k, v in params.items() if v not in (None, ""))
    to_sign = "&".join(f"{k}={v}" for k, v in items)
    # SHA-1 is Cloudinary's mandated signature algorithm, not a security digest.
    return hashlib.sha1(f"{to_sign}{secret}".encode()).hexdigest()  # noqa: S324


def build_upload_signature(folder: str, extra: dict | None = None) -> dict:
    """Return everything the client sends to Cloudinary's upload endpoint."""
    cloud = settings.CLOUDINARY_CLOUD_NAME
    api_key = settings.CLOUDINARY_API_KEY
    secret = settings.CLOUDINARY_API_SECRET
    if not (cloud and api_key and secret):
        raise CloudinaryNotConfigured
    timestamp = int(time.time())
    signed = {"folder": folder, "timestamp": timestamp, **(extra or {})}   # exactly what we sign
    return {
        "cloud_name": cloud,
        "api_key": api_key,
        "timestamp": timestamp,
        "folder": folder,
        "signature": _sign(signed, secret),
        **(extra or {}),
        "upload_url": f"https://api.cloudinary.com/v1_1/{cloud}/image/upload",
    }
