"""Throttle rates with real windows ("6/15m" = 6 per 15 minutes, not per minute)."""
import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from apps.common.throttles import ScopedRateThrottle, parse_rate


def test_windows_are_read_in_full():
    assert parse_rate("6/15m") == (6, 900)
    assert parse_rate("10/min") == (10, 60)
    assert parse_rate("1000/hour") == (1000, 3600)
    assert parse_rate("4/2h") == (4, 7200)
    assert parse_rate(None) == (None, None)
    with pytest.raises(ImproperlyConfigured):
        parse_rate("6/fortnight")


def test_password_reset_waits_at_most_15_minutes():
    # The test settings switch rate limits off, so read the real (base) value.
    from config.settings import base
    assert parse_rate(base.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["reset"]) == (6, 900)


def test_views_use_the_windowed_throttle():
    from apps.accounts import views_customer
    assert views_customer.ScopedRateThrottle is ScopedRateThrottle
    assert "apps.common.throttles.ScopedRateThrottle" in settings.REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"]
