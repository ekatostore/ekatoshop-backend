"""Structured API errors: {code, detail, ...extra} so clients never parse prose."""
from rest_framework.response import Response


def api_error(code, detail, status, **extra):
    """Return a machine-readable error. `code` is stable; `detail` is human text;
    `extra` carries fields like attempts_remaining / retry_after / resend_available_in."""
    return Response({"code": code, "detail": detail, **extra}, status=status)



from rest_framework.exceptions import APIException  # noqa: E402


class ApiConflict(APIException):
    """409 {code, detail, …extra} raised from service code."""
    status_code = 409

    def __init__(self, code, detail, **extra):
        super().__init__({"code": code, "detail": detail, **extra})
