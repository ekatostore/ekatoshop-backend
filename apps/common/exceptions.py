"""
REST framework error handler. Everything is DRF's default except rate limits,
whose built-in message ("Request was throttled. Expected available in 3417
seconds.") isn't something to show a customer. They become:

    429 {"code": "throttled", "detail": "Too many attempts. Please try again in 57 minutes.",
         "retry_after": 3417}          (plus the standard Retry-After header)
"""
import math

from rest_framework.exceptions import Throttled
from rest_framework.views import exception_handler as drf_exception_handler


def wait_phrase(seconds) -> str:
    """3417 -> "in 57 minutes"; 40 -> "in a minute"; 7200 -> "in about 2 hours"."""
    if seconds is None:
        return "in a little while"
    s = max(0, math.ceil(seconds))
    if s <= 60:
        return "in a minute"
    minutes = math.ceil(s / 60)
    if minutes < 120:
        return f"in {minutes} minutes"
    return f"in about {round(minutes / 60)} hours"


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if isinstance(exc, Throttled) and response is not None:
        response.data = {
            "code": "throttled",
            "detail": f"Too many attempts. Please try again {wait_phrase(exc.wait)}.",
            "retry_after": math.ceil(exc.wait) if exc.wait is not None else None,
        }
    return response
