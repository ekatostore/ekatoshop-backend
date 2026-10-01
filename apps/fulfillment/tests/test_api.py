import pytest

from apps.fulfillment.models import PurchaseOrder

pytestmark = pytest.mark.django_db

ISSUE = "/api/v1/fulfillment/purchase-orders/issue/"
LIST = "/api/v1/fulfillment/purchase-orders/"


def test_issue_po_is_owner_finance_only(api, staff_factory, target_met_campaign):
    campaign, _ = target_met_campaign
    body = {"campaign_id": str(campaign.id)}
    # Ops cannot move money (release) even though Ops runs fulfilment
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.post(ISSUE, body, format="json").status_code == 403
    # Finance can
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.post(ISSUE, body, format="json").status_code == 201


def test_supplier_payment_money_guard_and_postings(api, staff_factory, target_met_campaign):
    from decimal import Decimal

    from apps.ledger import chart
    from apps.ledger import services as ledger
    campaign, _ = target_met_campaign
    api.force_authenticate(user=staff_factory("owner@e.test2", "Owner"))
    po_id = api.post(ISSUE, {"campaign_id": str(campaign.id)}, format="json").data["id"]
    pay_url = f"{LIST}{po_id}/pay/"

    # Ops (no money) blocked
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    assert api.post(pay_url, {"kind": "deposit", "amount": "22236.00"},
                    format="json").status_code == 403

    # Finance records deposit -> prepayment posted, PO stage advances
    api.force_authenticate(user=staff_factory("fin2@e.test", "Finance"))
    r = api.post(pay_url, {"kind": "deposit", "amount": "22236.00"}, format="json")
    assert r.status_code == 201 and r.data["po_stage"] == "deposit_confirmed"
    assert ledger.balance(chart.SUPPLIER_PREPAYMENT, po_id=po_id) == Decimal("22236.00")


def test_advance_stage_requires_shipments_edit(api, staff_factory, target_met_campaign):
    campaign, _ = target_met_campaign
    api.force_authenticate(user=staff_factory("owner3@e.test", "Owner"))
    po_id = api.post(ISSUE, {"campaign_id": str(campaign.id)}, format="json").data["id"]
    adv = f"{LIST}{po_id}/advance-stage/"

    # Warehouse (shipments edit) can advance forward
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.post(adv, {"to_stage": "in_production"}, format="json").status_code == 200
    # backward is rejected
    assert api.post(adv, {"to_stage": "issued"}, format="json").status_code == 400
    # Support (view only) cannot advance
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.post(adv, {"to_stage": "shipped"}, format="json").status_code == 403


def test_po_list_readable_by_ops(api, staff_factory, target_met_campaign):
    campaign, _ = target_met_campaign
    api.force_authenticate(user=staff_factory("owner4@e.test", "Owner"))
    api.post(ISSUE, {"campaign_id": str(campaign.id)}, format="json")
    api.force_authenticate(user=staff_factory("ops3@e.test", "Ops manager"))
    r = api.get(LIST)
    assert r.status_code == 200 and r.data["count"] == 1
    assert PurchaseOrder.objects.count() == 1
