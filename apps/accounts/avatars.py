"""
Profile photos for customers and staff. Images go straight from the browser to
Cloudinary (signed upload) into a per-person folder; the profile PATCH then
saves the URL. Only an image from that person's own folder is accepted, so an
avatar can never point anywhere else. An empty value removes the photo and the
apps fall back to initials.
"""
from urllib.parse import urlparse

from django.conf import settings
from rest_framework.exceptions import ValidationError

ALLOWED_FORMATS = "jpg,jpeg,png,webp,heic"
MAX_BYTES = 5 * 1024 * 1024


def folder_for(kind, person_id):
    """kind: customers | staff."""
    base = getattr(settings, "CLOUDINARY_UPLOAD_FOLDER", "") or ""
    sub = f"avatars/{kind}/{person_id}"
    return f"{base}/{sub}" if base else sub


def clean_avatar_url(value, *, kind, person_id):
    """'' (remove) or an https Cloudinary image URL inside this person's folder."""
    value = (value or "").strip()
    if not value:
        return ""
    u = urlparse(value)
    cloud = getattr(settings, "CLOUDINARY_CLOUD_NAME", "")
    if u.scheme != "https" or u.netloc != "res.cloudinary.com" or \
            not u.path.startswith(f"/{cloud}/image/upload/") or \
            f"/{folder_for(kind, person_id)}/" not in u.path:
        raise ValidationError({"avatar_url": ["Upload the photo first (uploads/sign), then save "
                                              "the URL it returned."]})
    if len(value) > 500:
        raise ValidationError({"avatar_url": ["That URL is too long."]})
    return value
