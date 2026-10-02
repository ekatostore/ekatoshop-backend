"""File downloads work whatever the client's Accept header says (DRF would 406 them).

The website asks for the receipt with "Accept: application/pdf"; DRF checks Accept
against the view's renderers (JSON) before the view runs and refused it with 406,
so "Download PDF" always failed in production.
"""
import pytest

from apps.notifications.tests.conftest import paid_order
from apps.orders.enums import EscrowState

SHOP = "/api/v1/shop"


@pytest.mark.django_db
def test_receipt_pdf_with_the_websites_accept_header(api, campaign_factory, customer_factory):
    c = campaign_factory("DL01", moq=10)
    cust = customer_factory("0245600071")
    o = paid_order(cust, c)
    api.force_authenticate(user=cust)
    for accept in ("application/pdf", "application/pdf, application/json"):
        r = api.get(f"{SHOP}/orders/{o.id}/receipt/pdf/", HTTP_ACCEPT=accept)
        assert r.status_code == 200 and r.content[:4] == b"%PDF", (accept, r.status_code)
        assert r["Content-Type"] == "application/pdf"


@pytest.mark.django_db
def test_a_refusal_still_reads_as_json(api, campaign_factory, customer_factory):
    c = campaign_factory("DL02", moq=10)
    cust = customer_factory("0245600072")
    o = paid_order(cust, c)
    o.escrow_state = EscrowState.PENDING
    o.save(update_fields=["escrow_state"])
    api.force_authenticate(user=cust)
    r = api.get(f"{SHOP}/orders/{o.id}/receipt/pdf/", HTTP_ACCEPT="application/pdf")
    assert r.status_code == 409 and r.json()["code"] == "not_paid"


@pytest.mark.django_db
def test_flier_with_an_image_accept_header(client, campaign_factory):
    c = campaign_factory("DL03", moq=10)
    r = client.get(f"{SHOP}/campaigns/{c.id}/flier/", HTTP_ACCEPT="image/png")
    assert r.status_code == 200 and r["Content-Type"] == "image/png"
