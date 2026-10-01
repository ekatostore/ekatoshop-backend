import pytest

from apps.ledger import chart
from apps.ledger.models import LedgerAccount, LedgerCounter

pytestmark = pytest.mark.django_db


def test_seeded_chart_matches_source_of_truth():
    for code, name, atype, nb, control in chart.CHART:
        a = LedgerAccount.objects.get(code=code)
        assert (a.name, a.type, a.normal_balance, a.is_control) == (name, atype, nb, control)
    assert LedgerAccount.objects.count() == len(chart.CHART)


def test_counter_seeded():
    assert LedgerCounter.objects.get(name="journal_entry_no").value == 0
