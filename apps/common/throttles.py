"""
DRF throttles that understand windows like "15m", "2h" or "30s".

DRF's own parser reads only the first letter of the period, so "6/15m" would
silently mean 6 per *minute*. These classes read the number too: "6/15m" is
6 requests per 15 minutes. Plain "6/min", "1000/hour", "5/day" work as before.
Use these instead of rest_framework.throttling's classes everywhere.
"""
import re

from django.core.exceptions import ImproperlyConfigured
from rest_framework import throttling

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_RATE = re.compile(r"^\s*(\d+)\s*/\s*(\d*)\s*(s|sec|second|m|min|minute|h|hour|d|day)s?\s*$", re.I)


def parse_rate(rate):
    """'6/15m' -> (6, 900); '10/min' -> (10, 60); None -> (None, None)."""
    if rate is None:
        return None, None
    m = _RATE.match(str(rate))
    if not m:
        raise ImproperlyConfigured(f"Unrecognised throttle rate {rate!r} (use e.g. '6/15m', '10/min', '1000/hour').")
    num, multiple, unit = m.groups()
    seconds = _UNIT_SECONDS[unit[0].lower()] * (int(multiple) if multiple else 1)
    return int(num), seconds


class _WindowedRate:
    def parse_rate(self, rate):
        return parse_rate(rate)


class ScopedRateThrottle(_WindowedRate, throttling.ScopedRateThrottle):
    pass


class AnonRateThrottle(_WindowedRate, throttling.AnonRateThrottle):
    pass


class UserRateThrottle(_WindowedRate, throttling.UserRateThrottle):
    pass
