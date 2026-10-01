from datetime import date

import pytest

pytestmark = pytest.mark.django_db


def test_fee_post_money_guard(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.post("/api/v1/finance/fees/post/").status_code == 403
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.post("/api/v1/finance/fees/post/").status_code == 200


def test_reconciliation_requires_ledger_finance(api, staff_factory):
    body = {"statement_date": str(date(2026, 9, 20)), "lines": []}
    api.force_authenticate(user=staff_factory("ops2@e.test", "Ops manager"))
    assert api.post("/api/v1/finance/reconciliations/", body, format="json").status_code == 403
    api.force_authenticate(user=staff_factory("fin2@e.test", "Finance"))
    r = api.post("/api/v1/finance/reconciliations/", body, format="json")
    assert r.status_code == 201 and r.data["statement_lines"] == 0


def test_settlement_create_and_list(api, staff_factory):
    from django.utils import timezone
    api.force_authenticate(user=staff_factory("fin3@e.test", "Finance"))
    r = api.post("/api/v1/finance/settlements/",
                 {"paystack_settlement_id": "SET_9", "amount": "5000.00",
                  "settled_at": timezone.now().isoformat()}, format="json")
    assert r.status_code == 201
    assert api.get("/api/v1/finance/settlements/").data["count"] == 1
    # Ops cannot view settlements (no ledger_finance)
    api.force_authenticate(user=staff_factory("ops3@e.test", "Ops manager"))
    assert api.get("/api/v1/finance/settlements/").status_code == 403
