"""Staff alerts (the bell) and the audit log."""
from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from apps.accounts.auth import create_staff_session
from apps.accounts.models import StaffSession
from apps.notifications import staff_alerts
from apps.notifications.models import StaffAlert
from apps.notifications.tests.conftest import paid_order
from apps.platform.models import AuditLog
from apps.platform.services import record_audit

pytestmark = pytest.mark.django_db
ME = "/api/v1/ops/me/alerts"


def test_target_met_alerts_owner_and_money_roles(owner, staff_factory, campaign_factory,
                                                 customer_factory):
    ops = staff_factory("ops-al@e.test", "Ops manager")
    c = campaign_factory("AL01", moq=1)
    paid_order(customer_factory("0245580001"), c)       # crosses MOQ at payment
    kinds = lambda u: set(StaffAlert.objects.filter(recipient=u).values_list("kind", flat=True))  # noqa: E731
    assert {"target_reached", "moq_action"} <= kinds(owner)
    assert "target_reached" in kinds(ops) and "moq_action" not in kinds(ops)   # no money role
    assert AuditLog.objects.filter(action="campaign_target_met", target_ref=c.code,
                                   actor__isnull=True).exists()


def test_bell_endpoints(api, owner):
    for i in range(3):
        staff_alerts.emit("float_cover", title=f"t{i}", recipients=[owner])
    api.force_authenticate(user=owner)
    assert api.get(f"{ME}/summary/").data["unread"] == 3
    page = api.get(f"{ME}/", {"page_size": 2}).data
    assert len(page["results"]) == 2 and page["next"]
    first = page["results"][0]
    assert api.post(f"{ME}/{first['id']}/read/").status_code == 204
    assert api.get(f"{ME}/summary/").data["unread"] == 2
    cutoff = timezone.now() - timedelta(days=1)          # nothing that old -> nothing marked
    assert api.post(f"{ME}/read-all/", {"before": cutoff.isoformat()}, format="json").data["marked"] == 0
    assert api.post(f"{ME}/read-all/", {}, format="json").data["marked"] == 2


def test_dedupe_and_read_time_permissions(api, staff_factory):
    sup = staff_factory("sup-al@e.test", "Support")
    staff_alerts.emit("payout_failed", title="RF-1 failed", recipients=[sup], dedupe_key="payout_failed:x")
    staff_alerts.emit("payout_failed", title="RF-1 failed again", recipients=[sup],
                      dedupe_key="payout_failed:x")
    assert StaffAlert.objects.filter(recipient=sup).count() == 1
    assert StaffAlert.objects.get(recipient=sup).title == "RF-1 failed again"
    api.force_authenticate(user=sup)                     # Support can't view refunds_payouts
    assert api.get(f"{ME}/summary/").data["unread"] == 0


def test_passive_poll_does_not_slide_session(api, owner):
    raw, _ = create_staff_session(owner, _rf())
    sess = StaffSession.objects.get(staff=owner)
    old = timezone.now() - timedelta(hours=2)
    StaffSession.objects.filter(pk=sess.pk).update(last_active_at=old)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    api.get(f"{ME}/summary/", HTTP_X_PASSIVE_REQUEST="1")          # from 127.0.0.1 (trusted)
    sess.refresh_from_db()
    assert sess.last_active_at == old
    api.get(f"{ME}/summary/")
    sess.refresh_from_db()
    assert sess.last_active_at > old


def _rf():
    from django.test import RequestFactory
    return RequestFactory().get("/", REMOTE_ADDR="127.0.0.1", HTTP_USER_AGENT="pytest")


def test_audit_immutable_readable_and_filterable(api, owner, staff_factory):
    row = record_audit("refund_payout_failed", actor=None, target_type="refund",
                       target_ref="RF-9", metadata={"reason": "Invalid account"})
    with pytest.raises(RuntimeError):
        row.save()
    with pytest.raises(RuntimeError):
        row.delete()
    with pytest.raises(Exception), transaction.atomic():         # DB trigger (Postgres)
        AuditLog.objects.filter(pk=row.pk).update(action="tampered")
    record_audit("settings_changed", actor=owner, target_type="settings", target_ref="refund",
                 metadata={"keys": ["sla_working_days"]})
    api.force_authenticate(user=owner)
    rows = api.get("/api/v1/platform/audit/", {"actor": "system"}).data["results"]
    assert rows and all(r["actor_name"] == "System" for r in rows)
    assert rows[0]["summary"].startswith("Refund RF-9 payout failed") and rows[0]["tone"] == "bad"
    today = timezone.localdate().isoformat()
    assert api.get("/api/v1/platform/audit/", {"occurred_after": today}).data["count"] >= 2
    csv = api.get("/api/v1/platform/export/audit/", {"format": "csv"})
    assert csv.status_code == 200 and b"occurred_at,actor_name" in csv.content
    assert AuditLog.objects.filter(action="data_export", target_ref="audit").exists()
    fin = staff_factory("fin-au@e.test", "Finance")               # no settings_admin
    api.force_authenticate(user=fin)
    types = {r["target_type"] for r in api.get("/api/v1/platform/audit/").data["results"]}
    assert "refund" in types and "settings" not in types


def test_actions_are_audited_with_actor_name(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("AU02", moq=10)
    o = paid_order(customer_factory("0245580002"), c)
    api.force_authenticate(user=owner)
    api.post(f"/api/v1/orders/{o.id}/hold/", {"held": True, "reason": "Address"}, format="json")
    row = AuditLog.objects.get(action="order_held", target_ref=o.code)
    assert row.actor_name == owner.full_name and row.metadata["reason"] == "Address"
