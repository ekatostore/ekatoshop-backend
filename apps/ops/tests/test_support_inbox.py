"""Ops support inbox: rows, alerts, read state, assignment, filters, permissions."""
import pytest

from apps.notifications.models import StaffAlert

pytestmark = pytest.mark.django_db
SHOP = "/api/v1/shop/support"
OPS = "/api/v1/engagement/support"


def _open(api, cust, body="Where is my order?"):
    api.force_authenticate(user=cust)
    return api.post(f"{SHOP}/", {"topic": "delivery", "body": body}, format="json").data


def test_inbox_rows_alert_read_and_assign(api, owner, staff_factory, customer_factory):
    cust = customer_factory("0245620001")
    cust.full_name = "Ama Kyei"
    cust.save(update_fields=["full_name"])
    sup = staff_factory("sup-in@e.test", "Support")
    t = _open(api, cust)
    # everyone with support access got one alert
    assert StaffAlert.objects.filter(recipient=sup, kind="support_message").count() == 1
    api.force_authenticate(user=cust)
    api.post(f"{SHOP}/{t['id']}/reply/", {"body": "Hello?"}, format="json")
    assert StaffAlert.objects.filter(recipient=sup, kind="support_message").count() == 1  # refreshed
    api.force_authenticate(user=sup)
    rows = api.get(f"{OPS}/", {"status": "active"}).data["results"]
    row = rows[0]
    assert row["customer"]["name"] == "Ama Kyei" and row["unread_count"] == 2
    assert row["waiting_since"] and row["last_message"]["preview"] == "Hello?"
    assert "messages" not in row                                      # summary rows only
    assert api.get(f"{OPS}/counts/").data["unread"] == 1
    assert api.post(f"{OPS}/{t['id']}/read/").data["marked"] == 2
    assert StaffAlert.objects.get(recipient=sup, kind="support_message").read_at is not None
    r = api.post(f"{OPS}/{t['id']}/reply/", {"body": "On its way"}, format="json")
    assert r.status_code == 200 and r.data["assigned_to"]["name"] == sup.full_name  # auto-assign
    assert r.data["status"] == "pending" and r.data["waiting_since"] is None
    # next customer message alerts only the assignee
    StaffAlert.objects.all().delete()
    api.force_authenticate(user=cust)
    api.post(f"{SHOP}/{t['id']}/reply/", {"body": "Thanks"}, format="json")
    assert set(StaffAlert.objects.values_list("recipient_id", flat=True)) == {sup.id}
    api.force_authenticate(user=owner)
    a = api.post(f"{OPS}/{t['id']}/assign/", {"staff_id": "me"}, format="json").data
    assert a["assigned_to"]["id"] == str(owner.id)
    assert api.get(f"{OPS}/", {"assigned": "me"}).data["count"] == 1


def test_search_filters_and_support_can_resolve(api, staff_factory, customer_factory):
    cust = customer_factory("0245620002")
    t = _open(api, cust, "Card declined")
    sup = staff_factory("sup-rs@e.test", "Support")
    api.force_authenticate(user=sup)
    assert api.get(f"{OPS}/", {"search": "024 562 0002"}).data["count"] == 1
    assert api.get(f"{OPS}/", {"search": "nothing-matches"}).data["count"] == 0
    assert api.get(f"{OPS}/", {"topic": "delivery", "unread": "true"}).data["count"] == 1
    assert api.get(f"{OPS}/", {"status": "bogus"}).status_code == 400
    r = api.post(f"{OPS}/{t['id']}/resolve/")
    assert r.status_code == 200 and r.data["status"] == "resolved"
    assert api.post(f"{OPS}/{t['id']}/reopen/").data["status"] == "open"
    new = api.get(f"{OPS}/{t['id']}/messages/").data
    assert any(m["kind"] == "event" and m["author_name"] == "System" for m in new)


def test_warehouse_cannot_see_inbox(api, staff_factory):
    api.force_authenticate(user=staff_factory("wh-in@e.test", "Warehouse"))
    assert api.get(f"{OPS}/").status_code == 403
    assert api.get(f"{OPS}/counts/").status_code == 403
