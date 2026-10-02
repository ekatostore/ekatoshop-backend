"""Celery application. Reads config from Django settings (CELERY_ namespace)."""
import os

from celery import Celery
from celery.signals import setup_logging

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("ekatostore")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@setup_logging.connect
def use_django_logging(**kwargs):
    """
    Log the worker and beat through Django's LOGGING (console - what Render
    collects), like the API. Connecting to this signal tells Celery not to set
    logging up itself; its own setup replaced the handlers, so "celery@... ready",
    "beat: Starting..." and "Sending due task ..." never reached the logs.
    """
    import logging
    import logging.config

    from django.conf import settings

    config = getattr(settings, "LOGGING", None)
    if isinstance(config, dict) and config.get("version"):
        logging.config.dictConfig(config)
    else:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
