"""
Verified product reviews.

Only the buyer of a DELIVERED order can review it (one review per order, which
they can edit). Reviews belong to the product, so they show on every later
group buy of it. Public view: first name + initial ("Kofi M."), published only.
Photos: up to 4 images from the buyer's own Cloudinary reviews folder.
Ops can hide a review (abuse, private details) - it stays hidden even if the
buyer edits it - and every hide/publish is in the audit log.
"""
from urllib.parse import urlparse

from django.conf import settings
from django.db.models import Avg, Count
from rest_framework.exceptions import PermissionDenied, ValidationError

MAX_PHOTOS = 4
MAX_BODY = 1000


def public_name(full_name) -> str:
    parts = (full_name or "").split()
    if not parts:
        return "Verified buyer"
    return f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else parts[0]


def clean_photos(urls, customer):
    """Our Cloudinary, images only, the buyer's own reviews folder, <= MAX_PHOTOS."""
    urls = urls or []
    if not isinstance(urls, list) or len(urls) > MAX_PHOTOS:
        raise ValidationError({"photos": [f"Up to {MAX_PHOTOS} photos."]})
    cloud = getattr(settings, "CLOUDINARY_CLOUD_NAME", "")
    folder = f"{settings.CLOUDINARY_UPLOAD_FOLDER}/reviews/{customer.id}/"
    out = []
    for url in urls:
        u = urlparse(str(url))
        if (u.scheme != "https" or u.netloc != "res.cloudinary.com" or not u.path.startswith(f"/{cloud}/image/")
                or folder not in u.path):
            raise ValidationError({"photos": ["Photos must be uploaded through Ekatostore."]})
        out.append(str(url))
    return out


def can_review(order, customer) -> bool:
    return order.customer_id == customer.id and order.status == "delivered"


def save_review(order, customer, *, rating, body="", photos=None):
    """Create or update the buyer's review of this order."""
    from .models import ProductReview
    if order.customer_id != customer.id:
        raise PermissionDenied("Not your order.")
    if order.status != "delivered":
        raise ValidationError({"order": ["You can review once your order has been delivered."]})
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ValidationError({"rating": ["Choose 1 to 5 stars."]})
    body = (body or "").strip()
    if len(body) > MAX_BODY:
        raise ValidationError({"body": [f"Keep it under {MAX_BODY} characters."]})
    photos = clean_photos(photos, customer)
    campaign = order.campaign
    review, _ = ProductReview.objects.update_or_create(
        order=order,
        defaults={"customer": customer, "product_id": campaign.product_id, "campaign": campaign,
                  "rating": rating, "body": body, "photos": photos},
    )
    return review


def own_review(review) -> dict:
    return {"id": str(review.id), "rating": review.rating, "body": review.body, "photos": review.photos,
            "status": review.status, "created_at": review.created_at.isoformat(),
            "updated_at": review.updated_at.isoformat()}


def public_review(review) -> dict:
    return {"id": str(review.id), "rating": review.rating, "body": review.body, "photos": review.photos,
            "author": public_name(getattr(review.customer, "full_name", "")),
            "campaign_code": getattr(review.campaign, "code", None), "created_at": review.created_at.isoformat(),
            "verified": True}


def summary(product_id) -> dict:
    """Published reviews of a product: count, average (1 decimal), distribution 5..1."""
    from .models import ProductReview
    qs = ProductReview.objects.filter(product_id=product_id, status="published")
    agg = qs.aggregate(n=Count("id"), avg=Avg("rating"))
    dist = {str(r): 0 for r in range(5, 0, -1)}
    for row in qs.values("rating").annotate(n=Count("id")):
        dist[str(row["rating"])] = row["n"]
    return {"count": agg["n"] or 0, "average": round(float(agg["avg"]), 1) if agg["avg"] else None,
            "distribution": dist}


def set_visibility(review, *, published, actor, reason=""):
    from apps.platform.services import record_audit
    review.status = "published" if published else "hidden"
    review.hidden_reason = "" if published else (reason or "")[:200]
    review.save(update_fields=["status", "hidden_reason", "updated_at"])
    record_audit("review_published" if published else "review_hidden", actor=actor, target_type="review",
                 target_id=review.id, target_ref=f"{review.rating}★ · {public_name(review.customer.full_name)}",
                 metadata={"reason": review.hidden_reason} if not published else {})
    return review
