"""Amounts typed with thousands separators or currency marks are accepted
(a draft campaign with landed cost "24,999" could never be saved)."""
from decimal import Decimal

import pytest
from rest_framework import serializers

from apps.campaigns.serializers import CampaignAdminSerializer, CampaignCreateSerializer
from apps.common.drf_fields import LenientDecimalField

FIELD = LenientDecimalField(max_digits=14, decimal_places=2)


@pytest.mark.parametrize("typed, value", [
    ("24,999", Decimal("24999")),
    ("30%", Decimal("30")),
    ("24,999.50", Decimal("24999.50")),
    ("¥ 24,999.00", Decimal("24999.00")),
    ("24 999", Decimal("24999")),
    ("GHS 1,250", Decimal("1250")),
    ("24999", Decimal("24999")),
])
def test_typed_amounts_are_understood(typed, value):
    assert FIELD.run_validation(typed) == value


def test_real_mistakes_are_still_rejected():
    for bad in ("abc", "24.999.00", "12.345"):          # not a number / too many decimals
        with pytest.raises(serializers.ValidationError):
            FIELD.run_validation(bad)


def test_campaign_forms_use_it_for_every_amount():
    for ser in (CampaignAdminSerializer(), CampaignCreateSerializer()):
        assert isinstance(ser.fields["landed_cost_cny"], LenientDecimalField)


def test_every_model_serializer_accepts_typed_amounts():
    # Any ModelSerializer (set up in CommonConfig.ready) - e.g. a product's retail price.
    from apps.catalog.models import Product

    class ProductPrice(serializers.ModelSerializer):
        class Meta:
            model = Product
            fields = ["local_retail_ref", "landed_cost_last"]

    s = ProductPrice(data={"local_retail_ref": "GHS 31,500", "landed_cost_last": "24,999.00"}, partial=True)
    assert s.is_valid(), s.errors
    assert s.validated_data == {"local_retail_ref": Decimal("31500"), "landed_cost_last": Decimal("24999.00")}


def test_hand_declared_amounts_accept_them_too():
    from apps.finance.serializers import OwnerSweepSerializer
    from apps.fulfillment.serializers import ManualPOSerializer

    assert isinstance(OwnerSweepSerializer().fields["amount"], LenientDecimalField)
    assert isinstance(ManualPOSerializer().fields["deposit_pct"], LenientDecimalField)
