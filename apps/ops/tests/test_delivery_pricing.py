"""Delivery fee = item size x zone (+ extra units), or free warehouse pickup."""
from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError

from apps.orders.delivery import quote_delivery, zone_for


def camp(size="medium", product_size=""):
    return SimpleNamespace(product=SimpleNamespace(delivery_size=product_size, category=None),
                           category=SimpleNamespace(delivery_size=size))


def pickup_on():
    from apps.platform.models import Setting
    row, _ = Setting.objects.get_or_create(group="money", defaults={"payload": {}})
    row.payload = {**(row.payload or {}), "warehouse_pickup_enabled": True}
    row.save()


def addr(**kw):
    base = {"area": "", "city": "", "line1": "", "region": "", "delivery_fee": None}
    return SimpleNamespace(**{**base, **kw})


@pytest.mark.django_db
@pytest.mark.parametrize("place,region,zone", [
    ("Osu", "Greater Accra", "central_accra"),
    ("East Legon", "Greater Accra", "central_accra"),
    ("Tema", "Greater Accra", "accra_outskirts"),
    ("Kasoa", "Central", "accra_outskirts"),
    ("", "Greater Accra", "accra_outskirts"),          # region only
    ("Adum", "Ashanti", "kumasi"),
    ("Takoradi", "Western", "regional_capitals"),
    ("Yendi", "Northern", "rest"),
])
def test_zones(place, region, zone):
    assert zone_for(address=addr(area=place, region=region))["key"] == zone


@pytest.mark.django_db
def test_size_and_zone_set_the_fee():
    osu = addr(area="Osu", region="Greater Accra")
    assert quote_delivery(campaign=camp("small"), address=osu)["fee"] == "35.00"
    assert quote_delivery(campaign=camp("large"), address=osu)["fee"] == "200.00"
    assert quote_delivery(campaign=camp("medium", product_size="large"), address=osu)["fee"] == "200.00"   # product wins


@pytest.mark.django_db
def test_extra_units():
    osu = addr(area="Osu", region="Greater Accra")
    assert quote_delivery(campaign=camp("small"), quantity=3, address=osu)["fee"] == "55.00"     # 35 + 2 x 10
    assert quote_delivery(campaign=camp("large"), quantity=2, address=osu)["fee"] == "400.00"    # full fee each


@pytest.mark.django_db
def test_extra_large_is_pickup_only_and_pickup_is_free():
    pickup_on()
    q = quote_delivery(campaign=camp("xl"), address=addr(area="Osu", region="Greater Accra"))
    assert q["available"] is False and "pickup" in q["reason"]
    p = quote_delivery(campaign=camp("xl"), ship_to={"pickup": True})
    assert p["available"] and p["fee"] == "0.00" and p["method"] == "pickup"


@pytest.mark.django_db
def test_a_fee_staff_set_on_the_address_wins():
    assert quote_delivery(campaign=camp("large"), address=addr(area="Osu", delivery_fee=Decimal("150")))["fee"] == "150.00"


@pytest.mark.django_db
def test_free_delivery_only_for_small_and_medium():
    from apps.platform.models import Setting
    Setting.objects.update_or_create(group="money", defaults={"payload": {"free_delivery_over": "1000"}})
    osu = addr(area="Osu", region="Greater Accra")
    assert quote_delivery(campaign=camp("medium"), subtotal=Decimal("5000"), address=osu)["fee"] == "0.00"
    assert quote_delivery(campaign=camp("large"), subtotal=Decimal("5000"), address=osu)["fee"] == "200.00"


@pytest.mark.django_db
def test_checkout_refuses_delivery_of_extra_large_but_allows_pickup(campaign_factory, customer_factory):
    from apps.orders import services as osvc
    pickup_on()
    c = campaign_factory("DL01", moq=10)
    c.category.delivery_size = "xl"
    c.category.save(update_fields=["delivery_size"])
    cust = customer_factory("0245600099")
    with pytest.raises(ValidationError):
        osvc.checkout(customer=cust, campaign_id=c.id, quantity=1, ship_to={"region": "Greater Accra", "area": "Osu"})
    order, _pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1, ship_to={"pickup": True})
    assert order.delivery_fee == Decimal("0.00") and order.ship_to_snapshot["pickup"] is True


@pytest.mark.django_db
def test_pickup_follows_the_one_switch_in_ops():
    off = quote_delivery(campaign=camp("medium"), ship_to={"pickup": True})
    assert off["available"] is False                       # warehouse_pickup_enabled defaults to off
    pickup_on()
    assert quote_delivery(campaign=camp("medium"), ship_to={"pickup": True})["available"] is True

