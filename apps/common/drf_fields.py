"""
DRF fields that accept what people actually type.

LenientDecimalField: staff type amounts the way they write them - "24,999",
"¥ 24,999.00", "24 999" - and a plain DecimalField rejects all of those with
"A valid number is required." (which once made every save of a campaign draft
fail). Thousands separators, spaces and currency marks are removed first; the
usual decimal checks (digits, decimal places, min/max) then run as normal.
Note: a comma is always a thousands separator here (Ghana/China convention).

Applied everywhere: every ModelSerializer maps model DecimalFields to this
(CommonConfig.ready), and hand-declared amount fields use it directly - so no
form in Ops rejects "24,999" or "15%".
"""
import re

from django.db import models
from rest_framework import serializers

_NOISE = re.compile(r"(?i)GH₵|GHS|CNY|RMB|[¥￥₵$%,\s\u00a0\u202f'’]")


class LenientDecimalField(serializers.DecimalField):
    def to_internal_value(self, data):
        if isinstance(data, str):
            data = _NOISE.sub("", data)
        return super().to_internal_value(data)


def lenient_decimal_mapping():
    """ModelSerializer.serializer_field_mapping with every DecimalField made lenient."""
    return {**serializers.ModelSerializer.serializer_field_mapping, models.DecimalField: LenientDecimalField}
