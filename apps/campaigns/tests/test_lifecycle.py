from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.campaigns import services
from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign

pytestmark = pytest.mark.django_db


def test_publish_sets_fx_and_landed_cost(draft_campaign, fx, owner):
    c = services.publish(draft_campaign, owner)
    assert c.status == CampaignStatus.LIVE
    assert c.fx_rate == fx
    assert c.published_at is not None
    assert c.original_deadline == c.deadline
    # 3410 * 1.86 * 1.02 buffer
    assert str(c.landed_cost_ghs) == "6469.45"


def test_publish_requires_tiers(product, owner, fx):
    c = Campaign.objects.create(
        code="2002", product=product, supplier=product.default_supplier,
        category=product.category, title="No tiers", moq_target=50,
        deadline=timezone.now() + timedelta(days=7),
        landed_cost_cny="100.00", created_by=owner)
    with pytest.raises(ValidationError):
        services.publish(c, owner)


def test_publish_requires_future_deadline(draft_campaign, fx, owner):
    draft_campaign.deadline = timezone.now() - timedelta(days=1)
    draft_campaign.save()
    with pytest.raises(ValidationError):
        services.publish(draft_campaign, owner)


def test_illegal_transition_blocked(draft_campaign, fx, owner):
    services.publish(draft_campaign, owner)
    with pytest.raises(ValidationError):
        services.publish(draft_campaign, owner)   # already live


def test_extend_deadline_and_limit(draft_campaign, fx, owner):
    services.publish(draft_campaign, owner)
    new = draft_campaign.deadline + timedelta(days=2)
    services.extend_deadline(draft_campaign, new, owner)
    assert draft_campaign.extensions_used == 1
    with pytest.raises(ValidationError):        # only 1 allowed by default
        services.extend_deadline(draft_campaign, new + timedelta(days=2), owner)


def test_cancel_and_terminal(draft_campaign, owner):
    services.cancel(draft_campaign, owner)
    assert draft_campaign.status == CampaignStatus.CANCELLED
    with pytest.raises(ValidationError):
        services.mark_target_met(draft_campaign)   # terminal
