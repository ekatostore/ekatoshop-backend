"""Celery application. Reads config from Django settings (CELERY_ namespace)."""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("ekatostore")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
