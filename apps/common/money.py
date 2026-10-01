"""Money helpers. Always Decimal; never float."""
from decimal import ROUND_HALF_UP, Decimal

CENTS = Decimal("0.01")


def to_money(value) -> Decimal:
    """Quantize to 2dp using banker-safe half-up rounding."""
    return Decimal(str(value)).quantize(CENTS, rounding=ROUND_HALF_UP)


def round_to_step(value, step="10") -> Decimal:
    """Round to the nearest `step` (e.g. nearest GHS 10 on tier prices)."""
    step = Decimal(str(step))
    return (Decimal(str(value)) / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step
