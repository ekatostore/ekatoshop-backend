"""Rate limits answer in plain words, with a machine-readable code and wait."""
from rest_framework.exceptions import NotFound, Throttled

from apps.common.exceptions import exception_handler, wait_phrase


def test_wait_phrase():
    assert wait_phrase(40) == "in a minute"
    assert wait_phrase(61) == "in 2 minutes"
    assert wait_phrase(3417) == "in 57 minutes"
    assert wait_phrase(7200) == "in about 2 hours"
    assert wait_phrase(None) == "in a little while"


def test_throttled_response_is_friendly():
    resp = exception_handler(Throttled(wait=3417), {})
    assert resp.status_code == 429
    assert resp.data == {"code": "throttled", "detail": "Too many attempts. Please try again in 57 minutes.",
                         "retry_after": 3417}
    assert resp["Retry-After"] == "3417"


def test_other_errors_are_unchanged():
    resp = exception_handler(NotFound(), {})
    assert resp.status_code == 404 and resp.data == {"detail": "Not found."}
