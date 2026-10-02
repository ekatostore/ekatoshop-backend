"""The SMS channel is labelled with the provider texts actually go through."""
import pytest

from apps.notifications.models import NotificationChannelConfig


@pytest.mark.django_db
def test_sms_channel_says_sailup():
    assert NotificationChannelConfig.objects.get(channel="sms").provider == "Sailup"
