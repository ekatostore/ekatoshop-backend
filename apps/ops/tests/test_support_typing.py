"""Typing indicator in support chats: each side sees the other typing; it fades,
clears on send, and only the people in the conversation can see or set it."""
import pytest
from django.core.cache import cache

from apps.engagement.models import SupportThread
from apps.engagement.typing import set_typing, typing_state

SHOP = "/api/v1/shop/support"
STAFF = "/api/v1/engagement/support"


@pytest.fixture
def thread(db, customer_factory):
    cache.clear()
    customer = customer_factory("0245690301")
    customer.full_name = "Kofi Mensah"
    customer.save(update_fields=["full_name"])
    return SupportThread.objects.create(customer=customer, subject="Where is my laptop?")


@pytest.mark.django_db
def test_each_side_sees_the_other_typing(api, owner, thread):
    api.force_authenticate(user=thread.customer)
    assert api.post(f"{SHOP}/{thread.id}/typing/", {"typing": True}, format="json").status_code == 204

    api.force_authenticate(user=owner)
    assert api.get(f"{STAFF}/{thread.id}/typing/").json() == {"typing": True, "name": "Kofi"}
    assert api.post(f"{STAFF}/{thread.id}/typing/", {"typing": True}, format="json").status_code == 204

    api.force_authenticate(user=thread.customer)
    seen = api.get(f"{SHOP}/{thread.id}/typing/").json()
    assert seen["typing"] is True and seen["name"] == owner.full_name.split(" ")[0]


@pytest.mark.django_db
def test_stopping_clears_it(api, thread):
    api.force_authenticate(user=thread.customer)
    api.post(f"{SHOP}/{thread.id}/typing/", {"typing": True}, format="json")
    api.post(f"{SHOP}/{thread.id}/typing/", {"typing": False}, format="json")
    assert typing_state(thread.id, "customer") == {"typing": False, "name": None}


@pytest.mark.django_db
def test_it_fades_on_its_own(thread, monkeypatch):
    from apps.engagement import typing as t
    seen = {}
    monkeypatch.setattr(t.cache, "set", lambda key, value, timeout: seen.update(timeout=timeout))
    set_typing(thread.id, "staff", "Ama")
    assert seen["timeout"] == t.TTL and t.TTL <= 10      # never "typing..." forever


@pytest.mark.django_db
def test_other_customers_cannot_see_or_set_it(api, thread, customer_factory):
    stranger = customer_factory("0245690302")
    api.force_authenticate(user=stranger)
    assert api.get(f"{SHOP}/{thread.id}/typing/").status_code == 404
    assert api.post(f"{SHOP}/{thread.id}/typing/", {"typing": True}, format="json").status_code == 404
    assert typing_state(thread.id, "customer")["typing"] is False
