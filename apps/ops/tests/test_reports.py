"""Reports API contract: ops/reports/, ops/reports/{slug}/, export, schedules, shop/events."""
import pytest

from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db
R = "/api/v1/ops/reports"
SLUGS = ["conversion", "time-to-moq", "campaign-success", "categories", "refund-rate"]


def test_conversion_counts_events_and_paid(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("R001", moq=10)
    api.force_authenticate(user=None)
    for dev in ("d1", "d2", "d3"):
        assert api.post("/api/v1/shop/events/", {"event": "campaign_view",
                                                 "campaign_id": str(c.id), "device_id": dev,
                                                 "channel": "whatsapp"},
                        format="json").status_code == 202
    api.post("/api/v1/shop/events/", {"events": [
        {"event": "detail_open", "campaign_id": str(c.id), "device_id": "d1"},
        {"event": "detail_open", "campaign_id": str(c.id), "device_id": "d1"}]}, format="json")
    paid_order(customer_factory("0245550001"), c)
    api.force_authenticate(user=owner)
    r = api.get(f"{R}/conversion/", {"window": "30d"})
    assert r.status_code == 200, r.data
    counts = [s["count"] for s in r.data["steps"]]
    assert counts[0] == 3 and counts[1] == 1 and counts[-1] == 1
    assert r.data["window"] == "Last 30 days" and r.data["steps"][0]["share"] == 1
    assert "drop" not in r.data["steps"][0] and "drop" in r.data["steps"][1]
    row = r.data["by_campaign"][0]
    assert row["reference"] == c.code and row["paid"] == 1 and abs(row["rate"] - 1 / 3) < 1e-3
    whats = api.get(f"{R}/conversion/", {"channel": "whatsapp"}).data
    assert whats["steps"][0]["count"] == 3


@pytest.mark.parametrize("slug", SLUGS)
def test_every_slug_has_the_shape(api, owner, campaign_factory, customer_factory, slug):
    c = campaign_factory(f"S{SLUGS.index(slug)}", moq=1)
    paid_order(customer_factory(f"024556000{SLUGS.index(slug)}"), c)
    api.force_authenticate(user=owner)
    d = api.get(f"{R}/{slug}/", {"window": "90d", "compare": "none"}).data
    assert d["slug"] == slug and d["title"] and d["window"] == "Last 90 days"
    assert d["steps"] and isinstance(d["campaigns"], int) and isinstance(d["by_campaign"], list)
    assert all("dropDelta" not in s for s in d["steps"])        # compare=none
    if slug == "categories":
        assert all("drop" not in s for s in d["steps"])
    csv = api.get(f"{R}/{slug}/export/", {"window": "90d"})
    assert csv.status_code == 200 and csv["Content-Type"].startswith("text/csv")
    assert f'filename="{slug}-90d.csv"' in csv["Content-Disposition"]
    assert csv.content.decode().startswith("row_type,label,campaign_id")


def test_errors_and_permissions(api, owner, staff_factory):
    api.force_authenticate(user=owner)
    assert api.get(f"{R}/nope/").status_code == 404
    bad = api.get(f"{R}/conversion/", {"channel": "email"})
    assert bad.status_code == 400 and "channel" in bad.data
    empty = api.get(f"{R}/conversion/", {"window": "12m"}).data
    assert empty["by_campaign"] == [] and empty["steps"][0]["count"] == 0
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get(f"{R}/conversion/").status_code == 403


def test_overview_and_schedule(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("R010", moq=10)
    paid_order(customer_factory("0245550010"), c)
    api.force_authenticate(user=owner)
    o = api.get(f"{R}/", {"window": "30d"}).data
    assert o["window"] == "Last 30 days"
    assert [t["slug"] for t in o["tiles"]] == ["conversion", "time-to-moq", "campaign-success",
                                               "categories", "refund-rate"]
    assert o["kpis"] and o["funnel"] and o["top_categories"][0]["units"] == 1
    body = {"report": "conversion", "frequency": "weekly", "weekday": "monday",
            "day_of_month": None, "time": "08:00", "timezone": "GMT",
            "recipients": ["kwesi@ekatostore.co"], "attachments": ["pdf", "csv"]}
    r = api.post(f"{R}/schedules/", body, format="json")
    assert r.status_code == 201 and r.data["id"]
    assert api.post(f"{R}/schedules/", dict(body, report="nope"),
                    format="json").status_code == 400
