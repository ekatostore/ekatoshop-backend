import pytest

from apps.engagement.models import SecureFormLink

pytestmark = pytest.mark.django_db


def test_support_thread_customer_and_staff(api, referrer, staff_factory):
    api.force_authenticate(user=referrer)
    r = api.post("/api/v1/shop/support/", {"subject": "Where is my order?",
                 "message": "It's been 3 weeks"}, format="json")
    assert r.status_code == 201
    tid = r.data["id"]
    # staff with messaging (Support) can list + reply
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get("/api/v1/engagement/support/").status_code == 200
    rr = api.post(f"/api/v1/engagement/support/{tid}/reply/",
                  {"body": "Checking with the warehouse now."}, format="json")
    assert rr.status_code == 200 and rr.data["status"] == "pending"
    # Warehouse has no messaging -> 403
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get("/api/v1/engagement/support/").status_code == 403


def test_customer_note_rbac(api, referrer, staff_factory):
    body = {"customer": str(referrer.id), "body": "VIP buyer, handle with care."}
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.post("/api/v1/engagement/customer-notes/", body, format="json").status_code == 403
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.post("/api/v1/engagement/customer-notes/", body, format="json").status_code == 201


def test_secure_payout_link_flow(api, referrer, staff_factory):
    # staff issues the link (orders_customers edit -> Ops)
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    r = api.post(f"/api/v1/engagement/customers/{referrer.id}/payout-link/")
    assert r.status_code == 201
    link = SecureFormLink.objects.get(customer=referrer)
    # public consume with the token updates the payout number
    api.force_authenticate(user=None)
    c = api.post(f"/api/v1/secure/payout/{link.token}/",
                 {"momo_number": "0201234567"}, format="json")
    assert c.status_code == 200
    referrer.refresh_from_db()
    assert referrer.momo_payout_number == "+233201234567"
    # a used link can't be reused
    assert api.post(f"/api/v1/secure/payout/{link.token}/",
                    {"momo_number": "0209999999"}, format="json").status_code == 400


def test_tracking_before_shipment(api, referrer, live_campaign):
    from apps.orders import services as osvc
    order, pay = osvc.checkout(customer=referrer, campaign_id=live_campaign.id,
                               tier_id=live_campaign.tiers.first().id, quantity=1)
    osvc.confirm_payment(pay.id)
    api.force_authenticate(user=referrer)
    r = api.get(f"/api/v1/shop/orders/{order.id}/tracking/")
    assert r.status_code == 200 and r.data["stage"] is None
