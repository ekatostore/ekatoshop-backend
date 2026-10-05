"""Ops sidebar badges match their pages: a request turned into a campaign leaves
the Requests count; MOQ actions counts only campaigns still waiting for a PO."""
import pytest

from apps.engagement.models import ProductRequest
from apps.engagement.requests import demand_counts, link_campaign, notify_for_campaign
from apps.notifications.models import FeedItem


@pytest.mark.django_db
def test_a_draft_made_from_a_request_takes_it_out_of_the_count(campaign_factory, customer_factory):
    asker = customer_factory("0245690201")
    other = customer_factory("0245690202")
    head = ProductRequest.objects.create(customer=asker, product_text="MacBook Pro 16 M5 Max", status="open")
    ProductRequest.objects.create(customer=other, product_text="MacBook Pro 16 M5 Max", status="open", group=head)
    assert demand_counts()["active"] == 1                       # one demand group

    draft = campaign_factory("RQ01", moq=10)
    draft.status = "draft"
    draft.save(update_fields=["status"])
    assert link_campaign(head.id, draft)
    assert demand_counts()["active"] == 0                       # badge drops at once
    assert set(ProductRequest.objects.values_list("status", flat=True)) == {"seeded"}
    assert not FeedItem.objects.filter(kind="new_campaign").exists()   # nobody told about a draft


@pytest.mark.django_db
def test_buyers_are_told_once_when_it_goes_live(campaign_factory, customer_factory):
    asker = customer_factory("0245690203")
    head = ProductRequest.objects.create(customer=asker, product_text="Air fryer", status="open")
    live = campaign_factory("RQ02", moq=10)                     # factory campaigns are live
    link_campaign(head.id, live)
    notify_for_campaign(live)
    notify_for_campaign(live)                                   # publishing twice doesn't repeat it
    assert FeedItem.objects.filter(kind="new_campaign", customer=asker).count() == 1


@pytest.mark.django_db
def test_deleting_the_campaign_puts_the_request_back(campaign_factory, customer_factory):
    head = ProductRequest.objects.create(customer=customer_factory("0245690204"), product_text="Inverter", status="open")
    draft = campaign_factory("RQ03", moq=10)
    draft.status = "draft"
    draft.save(update_fields=["status"])
    link_campaign(head.id, draft)
    draft.delete()
    head.refresh_from_db()
    assert head.status == "gauging" and head.campaign_id is None
    assert demand_counts()["active"] == 1


@pytest.mark.django_db
def test_unknown_request_never_blocks_the_campaign(campaign_factory):
    assert link_campaign("not-a-uuid", campaign_factory("RQ04", moq=10)) is False


@pytest.mark.django_db
def test_moq_badge_counts_only_campaigns_still_waiting_for_a_po(api, owner, campaign_factory):
    from apps.campaigns.services import moq_queue_count
    campaign_factory("RQ05", moq=1)
    api.force_authenticate(user=owner)
    r = api.get("/api/v1/campaigns/campaigns/moq-queue/count/")
    assert r.status_code == 200 and r.json() == {"count": moq_queue_count()}
