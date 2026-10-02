"""The branded receipt: real company details (TIN from the company profile), and
names that would break markup-based PDFs (&, <) render fine."""
import datetime as dt

import pytest

from apps.notifications.tests.conftest import paid_order
from apps.orders.buyer import receipt, receipt_pdf
from apps.orders.receipt_pdf import draw_receipt, money


@pytest.mark.django_db
def test_receipt_carries_the_company_profile(campaign_factory, customer_factory):
    o = paid_order(customer_factory("0245600081"), campaign_factory("RB01", moq=10))
    seller = receipt(o)["seller"]
    assert seller["name"] == "Ekatostore"          # not the old lowercase default
    assert seller["tin"] == "P0054956811"           # set by platform 0009 when none was saved
    pdf, name = receipt_pdf(o)
    assert pdf[:5] == b"%PDF-" and name == f"receipt-{o.code}.pdf"


def test_tricky_text_never_breaks_the_pdf():
    paid = dt.datetime(2026, 10, 1, 19, 15, tzinfo=dt.timezone.utc)
    r = {"number": "RC-1", "issued_at": paid, "document": "Payment receipt",
         "seller": {"name": "Phones & <More>", "address": None, "tin": None},
         "billed_to": {"name": "Ama <b>Mensah</b> & Co", "phone": "", "email": None, "address": None},
         "lines": [{"description": "Cable & charger <USB-C>", "campaign_code": "9", "tier": None,
                    "qty": 2, "unit": "10", "total": "20"}],
         "delivery": "0", "vat": {"rate": "15", "amount": "2.61", "included": True},
         "wallet_applied": "0", "total": "20", "payment": {"method": None, "reference": None, "paid_at": None},
         "notes": ""}
    assert draw_receipt(r)[:5] == b"%PDF-"


def test_money():
    assert money("4250") == "GHS 4,250.00"
    assert money("35.5") == "GHS 35.50"


@pytest.mark.django_db
def test_any_staff_member_can_read_the_company_profile(api, staff_factory):
    staff = staff_factory("warehouse@ekatostore.co", "Warehouse")
    api.force_authenticate(user=staff)
    r = api.get("/api/v1/platform/company/")
    assert r.status_code == 200
    assert r.json() == {"name": "Ekatostore", "address": "", "tin": "P0054956811", "email": "", "phone": ""}


@pytest.mark.django_db
def test_company_profile_is_staff_only(api):
    assert api.get("/api/v1/platform/company/").status_code in (401, 403)
