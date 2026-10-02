"""The worker's pre-deploy step waits for the API's migrations (and gives up cleanly)."""
import pytest
from django.core.management import CommandError, call_command

from apps.common.management.commands import wait_for_migrations as cmd


# transaction=True: the command closes its connection after each check, which a
# test wrapped in a transaction wouldn't allow.
@pytest.mark.django_db(transaction=True)
def test_up_to_date_database_passes_straight_away(capsys):
    call_command("wait_for_migrations", "--timeout", "0")
    assert "up to date" in capsys.readouterr().out


def test_gives_up_when_migrations_never_arrive(monkeypatch):
    monkeypatch.setattr(cmd.Command, "pending", lambda self: [("django_celery_beat.0001_initial", False)])
    monkeypatch.setattr(cmd.time, "sleep", lambda s: None)
    with pytest.raises(CommandError, match="1 migration"):
        call_command("wait_for_migrations", "--timeout", "0")
