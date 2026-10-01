import pytest

pytestmark = pytest.mark.django_db

ACCOUNTS = "/api/v1/ledger/accounts/"
BALANCES = "/api/v1/ledger/accounts/balances/"
JOURNAL = "/api/v1/ledger/journal/"


def test_finance_can_read_ledger(api, staff_factory):
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.get(ACCOUNTS).status_code == 200
    assert api.get(JOURNAL).status_code == 200
    assert api.get(BALANCES).status_code == 200


def test_ops_cannot_read_ledger(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get(ACCOUNTS).status_code == 403
    assert api.get(JOURNAL).status_code == 403


def test_ledger_has_no_write_endpoint(api, staff_factory):
    # Finance has create on ledger_finance, so this proves the ROUTE is read-only (405),
    # not merely permission-blocked.
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    assert api.post(ACCOUNTS, {"code": "9999", "name": "x", "type": "asset",
                    "normal_balance": "debit"}, format="json").status_code == 405


def test_balances_reflect_postings(api, staff_factory):
    from apps.ledger import chart, services
    services.post(source_type="payment", legs=[
        services.debit(chart.CASH_PAYSTACK, "500"),
        services.credit(chart.CUSTOMER_ESCROW, "500")], description="p")
    api.force_authenticate(user=staff_factory("fin@e.test", "Finance"))
    rows = {r["code"]: r["balance"] for r in api.get(BALANCES).data}
    assert rows[chart.CASH_PAYSTACK] == "500.00"
    assert rows[chart.CUSTOMER_ESCROW] == "500.00"
