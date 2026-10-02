"""The worker and beat log through Django's LOGGING (so Render shows their messages)."""
import logging
from pathlib import Path

from celery.signals import setup_logging


def test_celery_hands_logging_to_django():
    import config.celery  # noqa: F401  - connects the receiver

    # Any receiver on setup_logging stops Celery replacing the logging setup.
    assert setup_logging.has_listeners()


def test_production_logging_shows_celery_info():
    # prod settings can't be imported in tests (they need real secrets), so read the rule.
    prod = (Path(__file__).resolve().parents[3] / "config" / "settings" / "prod.py").read_text(encoding="utf-8")
    assert '"celery": {"handlers": ["console"], "level": "INFO"' in prod


def test_receiver_runs_cleanly():
    from config.celery import use_django_logging

    use_django_logging()  # applies settings.LOGGING (or a basic INFO setup) without raising
    logging.getLogger("celery").info("worker logging check")
