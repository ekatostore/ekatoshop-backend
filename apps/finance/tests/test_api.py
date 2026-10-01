import pytest

from apps.finance import services

pytestmark = pytest.mark.django_db


def test_process_refund_money_guard(api, staff_factory, held_order):
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust)
    url = f"/api/v1/finance/refunds/{refund.id}/process/"
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.post(url).status_code == 403        # Ops cannot move money
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.post(url).status_code == 200


def test_ops_can_view_refunds(api, staff_factory, held_order):
    campaign, order, cust = held_order
    services.cancel_order(order, cust)
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get("/api/v1/finance/refunds/").status_code == 200   # view only
    # but Warehouse has no refunds_payouts view
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get("/api/v1/finance/refunds/").status_code == 403


def test_customer_cancel_endpoint(api, held_order):
    campaign, order, cust = held_order
    api.force_authenticate(user=cust)
    r = api.post(f"/api/v1/shop/orders/{order.id}/cancel/",
                 {"reason": "changed_mind"}, format="json")
    assert r.status_code == 201 and r.data["refund_code"]


def test_sweep_requires_money_role(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    assert api.post("/api/v1/finance/sweep/", {"amount": "100.00"},
                    format="json").status_code == 403
    api.force_authenticate(user=staff_factory("own@e.test", "Owner"))
    assert api.post("/api/v1/finance/sweep/", {"amount": "100.00"},
                    format="json").status_code == 201


def test_webhook_transfer_success_completes_refund(api, monkeypatch, held_order, staff_factory):
    import json
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust)
    services.process_refund(refund.id, staff_factory("fin@e.test", "Finance"))
    refund.refresh_from_db()
    monkeypatch.setattr("apps.orders.paystack.verify_signature", lambda raw, sig: True)
    payload = {"event": "transfer.success",
               "data": {"id": 7777, "reference": refund.transfer.reference}}
    r = api.post("/api/v1/webhooks/paystack/", data=json.dumps(payload),
                 content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE="sig")
    assert r.status_code == 200
    refund.refresh_from_db()
    assert refund.status == "completed"


def test_fail_and_refund_is_manual_and_money_guarded(api, staff_factory, held_order):
    campaign, order, cust = held_order          # campaign live, order held
    url = f"/api/v1/finance/campaigns/{campaign.id}/fail-and-refund/"
    api.force_authenticate(user=staff_factory("ops9@e.test", "Ops manager"))
    assert api.post(url).status_code == 403      # Ops cannot move money
    api.force_authenticate(user=staff_factory("fin9@e.test", "Finance"))
    r = api.post(url)
    assert r.status_code == 201 and r.data["refunds"] == 1
    order.refresh_from_db()
    assert order.status == "cancelled" and order.escrow_state == "refunded"
    from apps.campaigns.enums import CampaignStatus
    campaign.refresh_from_db()
    assert campaign.status == CampaignStatus.FAILED
