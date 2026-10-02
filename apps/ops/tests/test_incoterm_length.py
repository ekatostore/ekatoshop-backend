"""Incoterms with a named place fit (e.g. "FOB Guangzhou" - 13 characters; the old limit was 12)."""
from apps.catalog.models import Supplier
from apps.fulfillment.models import PurchaseOrder
from apps.fulfillment.serializers import ManualPOSerializer

LONG_PLACE = "FOB Guangzhou Nansha Port"   # 25 characters


def test_incoterm_fields_take_a_named_place():
    assert Supplier._meta.get_field("incoterm").max_length >= len(LONG_PLACE)
    assert PurchaseOrder._meta.get_field("incoterm").max_length >= len(LONG_PLACE)
    assert ManualPOSerializer().fields["incoterm"].max_length >= len(LONG_PLACE)
