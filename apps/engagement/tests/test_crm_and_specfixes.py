"""CRM customer directory, ledger balances, and manual-payment body."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser
from apps.campaigns import services as csvc
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.orders import services as osvc

pytestmark = pytest.mark.django_db


def _staff(email, role):
    return StaffUser.objects.create_user(email=email, full_name="X",
                                         password="pw-xxxxxxxxxx",
                                         role=Role.objects.get(name=role))


def _paid_order(phone="0245517788", qty=1):
    FxRate.objects.get_or_create(date=timezone.now().date(), defaults={"cny_to_ghs": "1.86"})
    duty, _ = DutyClass.objects.get_or_create(name="IT", defaults={"duty_rate": 5})
    cat, _ = Category.objects.get_or_create(name="Laptops", parent=None,
                                            defaults={"duty_class": duty})
    sup, _ = Supplier.objects.get_or_create(company_name="Vinsic",
                                            defaults={"min_order_qty": 1, "lead_time_max": 20})
    owner = _staff("build@e.test", "Owner")
    prod = Product.objects.create(sku_code="LP-1", title="HP", category=cat, default_supplier=sup)
    c = Campaign.objects.create(code="CRM1", product=prod, supplier=sup, category=cat,
                                title="HP", moq_target=1000,
                                deadline=timezone.now() + timedelta(days=14),
                                landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="S", sequence=1, unit_price_ghs="4250.00")
    csvc.publish(c, owner)
    cust = Customer.objects.create_customer(phone=phone, full_name="Ama Kyei")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id,
                               tier_id=c.tiers.first().id, quantity=qty)
    osvc.confirm_payment(pay.id)
    order.refresh_from_db()
    return cust, order


# ---- #8 customer CRM ----
def test_customer_list_has_annotations_and_search():
    cust, order = _paid_order()
    api = APIClient()
    api.force_authenticate(user=_staff("ops@e.test", "Ops manager"))
    r = api.get("/api/v1/engagement/customers/?search=Ama")
    assert r.status_code == 200
    row = next(x for x in r.data["results"] if x["id"] == str(cust.id))
    assert row["order_count"] == 1
    assert Decimal(row["held_funds"]) == order.total_amount
    assert Decimal(row["lifetime_value"]) == order.total_amount


def test_customer_detail_has_orders_by_status():
    cust, _ = _paid_order(phone="0209990000")
    api = APIClient()
    api.force_authenticate(user=_staff("ops2@e.test", "Ops manager"))
    r = api.get(f"/api/v1/engagement/customers/{cust.id}/")
    assert r.status_code == 200 and "orders_by_status" in r.data
    assert "wallet_balance" in r.data


def test_customer_crm_rbac():
    api = APIClient()
    api.force_authenticate(user=_staff("wh@e.test", "Warehouse"))
    assert api.get("/api/v1/engagement/customers/").status_code == 403


# ---- #5 ledger balances ----
def test_balances_returns_rows_with_totals():
    _cust, order = _paid_order(phone="0201110000")
    api = APIClient()
    api.force_authenticate(user=_staff("fin@e.test", "Finance"))
    r = api.get("/api/v1/ledger/accounts/balances/")
    assert r.status_code == 200
    escrow = next(x for x in r.data if x["code"] == "2000")   # Customer escrow
    assert set(escrow) >= {"code", "name", "type", "currency", "debit_total",
                           "credit_total", "balance"}
    assert Decimal(escrow["balance"]) == order.total_amount


# ---- #4 manual payment with body ----
def test_record_payment_accepts_body():
    _cust, order = _paid_order(phone="0207770000", qty=1)
    # make a fresh unpaid order to record against
    cust2 = Customer.objects.create_customer(phone="0206660000", full_name="B")
    o2, _ = osvc.checkout(customer=cust2, campaign_id=order.campaign_id,
                          tier_id=order.chosen_tier_id, quantity=1)
    api = APIClient()
    api.force_authenticate(user=_staff("ops3@e.test", "Ops manager"))
    r = api.post(f"/api/v1/orders/{o2.id}/record-payment/",
                 {"channel": "mobile_money", "reference": "MM-123", "note": "walk-in"},
                 format="json")
    assert r.status_code == 201
    assert r.data["status"] == "succeeded" and "payment_id" in r.data


def test_customer_suspend_and_field_present():
    cust, _ = _paid_order(phone="0205550000")
    api = APIClient()
    api.force_authenticate(user=_staff("ops4@e.test", "Ops manager"))
    row = api.get("/api/v1/engagement/customers/").data["results"][0]
    assert "is_suspended" in row
    r = api.post(f"/api/v1/engagement/customers/{cust.id}/suspend/")
    assert r.status_code == 200
    cust.refresh_from_db()
    assert cust.is_suspended is True
    r2 = api.post(f"/api/v1/engagement/customers/{cust.id}/unsuspend/")
    assert r2.status_code == 200
    cust.refresh_from_db()
    assert cust.is_suspended is False


def test_customer_suspend_requires_edit():
    cust, _ = _paid_order(phone="0205550001")
    api = APIClient()
    api.force_authenticate(user=_staff("wh2@e.test", "Warehouse"))
    assert api.post(f"/api/v1/engagement/customers/{cust.id}/suspend/").status_code == 403
