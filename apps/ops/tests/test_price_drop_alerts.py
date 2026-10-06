"""'The laptop you saved just got cheaper': savers who haven't joined, once per tier."""
import pytest

from apps.engagement.models import SavedCampaign
from apps.engagement.saved_alerts import notify_price_drop
from apps.notifications.models import FeedItem
from apps.notifications.tests.conftest import paid_order


@pytest.fixture
def tiered(campaign_factory):
    from apps.campaigns.models import CampaignTier
    c = campaign_factory("PD01", moq=50)                 # tier 1: GHS 4,250 from the first unit
    CampaignTier.objects.create(campaign=c, label="T2", sequence=2, unit_price_ghs="3990.00", min_quantity=20)
    return c, sorted(c.tiers.all(), key=lambda t: t.sequence)


@pytest.mark.django_db
def test_savers_who_have_not_joined_are_told_once(tiered, customer_factory):
    c, tiers = tiered
    saver, joiner = customer_factory("0245690501"), customer_factory("0245690502")
    SavedCampaign.objects.create(customer=saver, campaign=c)
    SavedCampaign.objects.create(customer=joiner, campaign=c)
    paid_order(joiner, c)
    assert notify_price_drop(c, tiers[0], tiers[1]) == 1                # 4,250 -> 3,990
    assert notify_price_drop(c, tiers[0], tiers[1]) == 0                # never repeated
    item = FeedItem.objects.get(kind="price_drop")
    assert item.customer_id == saver.id and "Price drop" in item.title


@pytest.mark.django_db
def test_no_alert_when_the_price_did_not_drop(tiered, customer_factory):
    c, tiers = tiered
    SavedCampaign.objects.create(customer=customer_factory("0245690503"), campaign=c)
    assert notify_price_drop(c, tiers[0], tiers[0]) == 0                # same tier
    assert notify_price_drop(c, tiers[1], tiers[0]) == 0                # price went up


@pytest.mark.django_db
def test_pulse_reports_recent_joins(api, campaign_factory, customer_factory):
    c = campaign_factory("PD02", moq=10)
    paid_order(customer_factory("0245690504"), c)
    data = api.get(f"/api/v1/shop/campaigns/{c.id}/pulse/").json()
    assert data["joins_last_hour"] >= 1 and data["last_join_at"] and data["committed_units"] >= 1
