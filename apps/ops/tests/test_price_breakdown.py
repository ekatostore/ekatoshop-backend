"""'Where your money goes': the parts match accounting + checkout and add up to the price."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.campaigns.breakdown import price_breakdown


@pytest.fixture
def costs(monkeypatch):
    # Landed GHS 800 = factory 500 + freight & duty 300; category duty 20%.
    monkeypatch.setattr("apps.fulfillment.services.po_unit_costs", lambda c: {
        "split": True, "unit_cost_ghs": Decimal("500"), "landed_ghs": Decimal("800"),
        "freight_duty_ghs": Decimal("300")})
    monkeypatch.setattr("apps.catalog.models.effective_duty_class", lambda cat: SimpleNamespace(duty_rate=20))
    return SimpleNamespace(landed_cost_ghs=Decimal("800"), landed_cost_cny=None, category_id=1, category=None)


@pytest.mark.django_db
def test_parts_add_up_to_the_price(costs, settings):
    settings.VAT_RATE_PERCENT = 15
    b = price_breakdown(costs, "1150", mode="amounts")
    amounts = {p["key"]: Decimal(p["amount"]) for p in b["parts"]}
    assert amounts == {"factory": Decimal("500.00"), "duty": Decimal("100.00"), "shipping": Decimal("200.00"),
                       "vat": Decimal("150.00"), "ekatostore": Decimal("200.00")}
    assert sum(amounts.values()) == Decimal("1150.00")


@pytest.mark.django_db
def test_percent_mode_hides_exact_amounts(costs):
    b = price_breakdown(costs, "1150", mode="percent")
    assert b["mode"] == "percent" and all("amount" not in p for p in b["parts"])
    assert round(sum(p["percent"] for p in b["parts"])) == 100


@pytest.mark.django_db
def test_off_or_no_cost_shows_nothing(costs):
    assert price_breakdown(costs, "1150", mode="off") is None
    assert price_breakdown(SimpleNamespace(landed_cost_ghs=None, landed_cost_cny=None), "1150", mode="amounts") is None


@pytest.mark.django_db
def test_without_supplier_cost_one_honest_part(costs, monkeypatch):
    monkeypatch.setattr("apps.fulfillment.services.po_unit_costs", lambda c: {
        "split": False, "unit_cost_ghs": Decimal("800"), "landed_ghs": Decimal("800"), "freight_duty_ghs": None})
    keys = [p["key"] for p in price_breakdown(costs, "1150", mode="amounts")["parts"]]
    assert keys == ["landed", "vat", "ekatostore"]


@pytest.mark.django_db
def test_price_below_cost_never_shows_a_negative_share(costs, settings):
    settings.VAT_RATE_PERCENT = 15
    b = price_breakdown(costs, "900", mode="amounts")
    fee = next(p for p in b["parts"] if p["key"] == "ekatostore")
    assert Decimal(fee["amount"]) >= 0
