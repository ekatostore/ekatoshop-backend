"""
One run per scheduled tick, even when two schedulers overlap.

The scheduler (Celery beat) runs inside the worker. During a deploy Render
starts the new worker before stopping the old one, so for about a minute two
schedulers send the same jobs (seen in the logs: drain-outbox received twice
at the same second). The first copy of a job takes a short Redis lock; any
copy arriving within `window` seconds skips itself. Windows are a bit shorter
than each job's interval, so the next real run is never blocked.

Only for jobs the scheduler runs - nothing calls these directly.
"""
import functools
import logging

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger("ekatostore.scheduling")


def scheduled_once(window: int):
    def decorate(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            if getattr(settings, "SCHEDULED_TASK_LOCKS", True):
                key = f"scheduled-once:{fn.__module__}.{fn.__name__}"
                if not cache.add(key, 1, timeout=window):
                    logger.info("Skipped %s: another copy started in the last %ss (two schedulers during a deploy).",
                                fn.__name__, window)
                    return {"skipped": "duplicate"}
            return fn(*args, **kwargs)
        return run
    return decorate
