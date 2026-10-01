"""Finance/ops gaps batch (see CHANGES-finance-ops-gaps.md)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.campaigns import services as csvc
from apps.finance import services as fin
from apps.finance.models import Refund
from apps.fulfillment import services as fsvc
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db


def test_deadline_keeps_missed_campaign_in_closing(campaign_factory, customer_factory, api,
                                                   owner):
    c = campaign_factory("F001", moq=10)
    paid_order(customer_factory("0245530001"), c)
    c.deadline = timezone.now() - timedelta(minutes=1)
    c.save(update_fields=["deadline"])
    moved = csvc.close_due_campaigns()
    c.refresh_from_db()
    assert moved["awaiting_finance"] == 1
    assert c.status == "closing" and c.closed_at is not None
    api.force_authenticate(user=owner)
    rows = api.get("/api/v1/campaigns/campaigns/", {"refund_pending": "true"}).data["results"]
    assert [r["id"] for r in rows] == [str(c.id)] and rows[0]["refund_pending"] is True
    refunds = fin.refund_failed_campaign(c, actor=owner)
    assert len(refunds) == 1


def test_release_moves_cash_and_accrues_freight_duty(campaign_factory, customer_factory, owner):
    c = campaign_factory("F002", moq=1)
    c.supplier_unit_cost_cny = Decimal("3000.00")
    c.save(update_fields=["supplier_unit_cost_cny"])
    o = paid_order(customer_factory("0245530002"), c)
    c.refresh_from_db()
    po = fsvc.release_and_issue_po(c.id, owner)
    assert ledger.balance(chart.CASH_OPERATING) == o.total_amount
    assert po.freight_est_ghs + po.duty_est_ghs > 0
    assert ledger.balance(chart.ACCRUED_FREIGHT_DUTY) == po.freight_est_ghs + po.duty_est_ghs


def test_shipment_bill_trues_up(campaign_factory, customer_factory, owner):
    c = campaign_factory("F003", moq=1)
    c.supplier_unit_cost_cny = Decimal("3000.00")
    c.save(update_fields=["supplier_unit_cost_cny"])
    paid_order(customer_factory("0245530003"), c)
    c.refresh_from_db()
    po = fsvc.release_and_issue_po(c.id, owner)
    ship = fsvc.create_shipment(mode="sea", route_origin="GZ", route_destination="Tema",
                                po_ids=[po.id], actor=owner)
    cost = fsvc.record_shipment_cost(ship.id, kind="freight", amount_ghs="100.00", actor=owner)
    assert cost.variance_ghs == Decimal("100.00") - po.freight_est_ghs
    assert ledger.balance(chart.FREIGHT_EXPENSE) == Decimal("100.00")


def test_finance_moves_po_into_production(api, staff_factory, campaign_factory,
                                         customer_factory, owner):
    c = campaign_factory("F004", moq=1)
    paid_order(customer_factory("0245530004"), c)
    c.refresh_from_db()
    po = fsvc.release_and_issue_po(c.id, owner)
    fsvc.record_supplier_payment(po.id, kind="deposit", amount="100.00", actor=owner)
    finance = staff_factory("fin@e.test", "Finance")
    api.force_authenticate(user=finance)
    r = api.post(f"/api/v1/fulfillment/purchase-orders/{po.id}/advance-stage/",
                 {"to_stage": "in_production"}, format="json")
    assert r.status_code == 200 and r.data["stage"] == "in_production"
    assert r.data["deposit_confirmed_at"]


def test_manual_number_needs_owner_approval(api, staff_factory, campaign_factory,
                                            customer_factory, owner, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.initiate_transfer",
                        lambda **kw: {"transfer_code": f"TRF_{kw['reference']}"})
    c = campaign_factory("F005", moq=10)
    o = paid_order(customer_factory("0245530005"), c)
    refund = fin.cancel_order(o, o.customer)
    fin.process_refund(refund.id, owner)
    fin.fail_refund(Refund.objects.get(id=refund.id).transfer.reference, "Invalid account")
    finance = staff_factory("fin2@e.test", "Finance")
    r = fin.resolve_refund(refund.id, "manual_number", finance, new_number="0205551234")
    assert r.pending_number and Refund.objects.get(id=refund.id).failure_code == "invalid_account"
    api.force_authenticate(user=owner)
    resp = api.post(f"/api/v1/finance/refunds/{refund.id}/approve-number/", {"approve": True},
                    format="json")
    assert resp.status_code == 200 and resp.data["status"] == "processing"
    assert resp.data["destination_provider"] == "Telecel Cash"


def test_buyer_takes_store_credit(api, campaign_factory, customer_factory):
    c = campaign_factory("F006", moq=10)
    cust = customer_factory("0245530006")
    o = paid_order(cust, c)
    refund = fin.cancel_order(o, cust)
    api.force_authenticate(user=cust)
    assert api.get("/api/v1/shop/refunds/").data["results"][0]["can_take_store_credit"]
    r = api.post(f"/api/v1/shop/refunds/{refund.id}/accept-store-credit/")
    assert r.status_code == 200 and r.data["status"] == "completed"
    cust.refresh_from_db()
    assert cust.wallet_balance == refund.amount


def test_reconciliation_scoped_to_statement_day(api, owner, campaign_factory,
                                                customer_factory):
    c = campaign_factory("F007", moq=10)
    paid_order(customer_factory("0245530007"), c)
    yesterday = timezone.localtime().date() - timedelta(days=1)
    run = fin.reconcile(statement_lines=[], statement_date=yesterday, actor=owner)
    assert run.lines.count() == 0          # today's payment isn't "missing" yesterday
    run = fin.reconcile(statement_lines=[], statement_date=timezone.localtime().date(),
                        actor=owner)
    line = run.lines.get()
    assert line.result == "missing_at_provider" and line.phone and line.order_id
    api.force_authenticate(user=owner)
    base = "/api/v1/finance"
    assert api.post(f"{base}/reconciliations/{run.id}/accept/").status_code == 400
    assert api.post(f"{base}/reconciliation-lines/{line.id}/resolve/",
                    {"resolution": "timing"}, format="json").status_code == 200
    assert api.post(f"{base}/reconciliations/{run.id}/accept/").status_code == 200


def test_dashboard_month_and_cash_movements(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("F008", moq=10)
    paid_order(customer_factory("0245530008"), c)
    api.force_authenticate(user=owner)
    month = timezone.localtime().strftime("%Y-%m")
    d = api.get("/api/v1/platform/analytics/financial/", {"month": month}).data
    assert d["flows"]["collections_count"] == 1 and d["cover_series"]
    m = api.get("/api/v1/ledger/cash-movements/",
                {"date": timezone.localtime().date().isoformat(), "account": "1000"}).data
    mv = m["accounts"][0]["movements"][0]
    assert mv["direction"] == "in" and mv["balance_after"] == mv["amount"]


def test_manual_po_pdf_and_overdue(api, owner, campaign_factory):
    from apps.catalog.models import Product, Supplier
    campaign_factory("F009", moq=10)
    sup = Supplier.objects.get(company_name="Vinsic")
    prod = Product.objects.first()
    prod.supplier_unit_cost_cny = Decimal("50.00")
    prod.save(update_fields=["supplier_unit_cost_cny"])
    api.force_authenticate(user=owner)
    r = api.post("/api/v1/fulfillment/purchase-orders/",
                 {"supplier": str(sup.id), "lines": [{"product": str(prod.id), "quantity": 10}],
                  "eta": (timezone.localtime().date() - timedelta(days=1)).isoformat()},
                 format="json")
    assert r.status_code == 201, r.data
    assert r.data["total_cny"] == "500.00" and r.data["overdue"] is True
    ids = [x["id"] for x in api.get("/api/v1/fulfillment/purchase-orders/",
                                    {"overdue": "true"}).data["results"]]
    assert r.data["id"] in ids
    pdf = api.get(f"/api/v1/fulfillment/purchase-orders/{r.data['id']}/pdf/")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
