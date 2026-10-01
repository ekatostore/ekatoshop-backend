"""Things the Render deployment relies on."""
import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings

from apps.accounts.models import StaffUser

STRONG = "correct-horse-battery-staple-42"


@pytest.mark.django_db
def test_create_owner_makes_a_full_access_owner(monkeypatch):
    monkeypatch.setenv("DJANGO_OWNER_PASSWORD", STRONG)
    call_command("create_owner", "--email",
                 "Boss@Ekatostore.co", "--name", "Ama Boss")
    u = StaffUser.objects.get(email="boss@ekatostore.co")
    assert u.role.name == "Owner" and u.is_superuser and u.check_password(
        STRONG)
    # never silently changes an existing account
    with pytest.raises(CommandError):
        call_command("create_owner", "--email",
                     "boss@ekatostore.co", "--name", "Again")


@pytest.mark.django_db
def test_create_owner_rejects_weak_passwords(monkeypatch):
    monkeypatch.setenv("DJANGO_OWNER_PASSWORD", "123")
    with pytest.raises(CommandError):
        call_command("create_owner", "--email",
                     "weak@ekatostore.co", "--name", "Weak")
    assert not StaffUser.objects.filter(email="weak@ekatostore.co").exists()


@pytest.mark.django_db
def test_create_owner_promote(monkeypatch, owner):
    monkeypatch.setenv("DJANGO_OWNER_PASSWORD", STRONG)
    other = StaffUser.objects.create_user(
        "staff@ekatostore.co", STRONG, full_name="Staff")
    call_command("create_owner", "--email", "staff@ekatostore.co", "--promote")
    other.refresh_from_db()
    assert other.role.name == "Owner"


def _prod_like_middleware():
    from django.conf import settings
    mw = list(settings.MIDDLEWARE)
    return ["apps.common.health_middleware.HealthCheckMiddleware", *mw]


@pytest.mark.django_db
def test_health_answers_render_checks_despite_https_redirect_and_host_checks(client):
    """Render checks over plain HTTP inside its network, possibly with an internal Host."""
    with override_settings(MIDDLEWARE=_prod_like_middleware(), SECURE_SSL_REDIRECT=True,
                           ALLOWED_HOSTS=["api.ekatostore.co"]):
        r = client.get("/health/", HTTP_HOST="10.12.3.4:10000")
        assert r.status_code == 200 and r.json(
        ) == {"status": "ok", "database": True}
        # everything else still gets the normal protections
        other = client.get("/api/v1/shop/config/", HTTP_HOST="10.12.3.4:10000")
        assert other.status_code == 400


@pytest.mark.django_db
def test_private_network_calls_are_not_redirected_or_rejected(client):
    """The frontend on Render calls http://<internal-host>:10000 - no X-Forwarded-Proto."""
    from apps.accounts import clientinfo
    mw = ["apps.common.health_middleware.HealthCheckMiddleware",
          "apps.common.private_network.PrivateNetworkMiddleware", *_prod_like_middleware()[1:]]
    # The trusted networks are cached; clear around the override (as test_client_location does).
    clientinfo._trusted_networks.cache_clear()
    try:
        _check_private_network_calls(client, mw)
    finally:
        clientinfo._trusted_networks.cache_clear()


def _check_private_network_calls(client, mw):
    with override_settings(MIDDLEWARE=mw, SECURE_SSL_REDIRECT=True, ALLOWED_HOSTS=["api.ekatostore.co"],
                           SECURE_PROXY_SSL_HEADER=(
                               "HTTP_X_FORWARDED_PROTO", "https"),
                           TRUSTED_PROXY_IPS=["10.0.0.0/8"]):
        internal = client.get(
            "/api/v1/shop/config/", HTTP_HOST="ekatostore-api-ab1c:10000", REMOTE_ADDR="10.20.0.7")
        assert internal.status_code == 200
        # A public request over plain http is still redirected to https...
        public_http = client.get("/api/v1/shop/config/", HTTP_HOST="api.ekatostore.co", REMOTE_ADDR="41.66.200.12",
                                 HTTP_X_FORWARDED_PROTO="http")
        assert public_http.status_code == 301
        # ...and an outsider can't borrow the private-network treatment.
        outsider = client.get(
            "/api/v1/shop/config/", HTTP_HOST="ekatostore-api-ab1c:10000", REMOTE_ADDR="41.66.200.12")
        assert outsider.status_code == 400
