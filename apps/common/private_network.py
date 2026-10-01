"""
Calls from the frontend over Render's private network (API_BASE_URL set to the
backend's internal address) never touch the internet, so no public proxy adds
X-Forwarded-Proto, and they carry Render's internal hostname. Left alone, Django
would redirect them to https:// and reject the internal Host.

For a request from a trusted private address (TRUSTED_PROXY_IPS) WITHOUT
X-Forwarded-Proto - i.e. one that never passed Render's public proxy, which
always sets it - this treats it as HTTPS on the public API host
(DJANGO_ALLOWED_HOSTS[0]). Public traffic is untouched.
"""
from django.conf import settings

from apps.accounts.clientinfo import _is_trusted


class PrivateNetworkMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        meta = request.META
        if "HTTP_X_FORWARDED_PROTO" not in meta and _is_trusted(meta.get("REMOTE_ADDR")):
            meta["HTTP_X_FORWARDED_PROTO"] = "https"
            public = next((h for h in settings.ALLOWED_HOSTS if h and not h.startswith(".") and h != "*"), None)
            if public:
                meta["HTTP_HOST"] = public
        return self.get_response(request)
