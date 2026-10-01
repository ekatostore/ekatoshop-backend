"""Fixtures shared by every app's tests."""
import pytest


@pytest.fixture(autouse=True)
def _mock_paystack_refunds(monkeypatch):
    """Refunds go back to the paying transaction via Paystack's Refund API; tests
    never hit the network."""
    import itertools
    seq = itertools.count(1)
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund",
                        lambda **kw: {"id": 900000 + next(seq), "status": "pending"})
