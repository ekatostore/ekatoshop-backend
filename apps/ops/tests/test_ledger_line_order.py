"""Ledger lines page in a fully defined order (no skipped/repeated lines between pages)."""
import warnings

import pytest
from django.core.paginator import UnorderedObjectListWarning
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from apps.ledger.views import JournalLineViewSet


def _order(query: str):
    view = JournalLineViewSet()
    view.request = Request(APIRequestFactory().get(f"/api/v1/ledger/lines/{query}"))
    view.format_kwarg = None
    view.action = "list"
    return list(view.filter_queryset(view.get_queryset()).query.order_by)


@pytest.mark.django_db
def test_default_and_requested_orders_are_fully_defined():
    assert _order("") == ["-posted_at", "-journal_entry__entry_no", "id"]
    assert _order("?ordering=posted_at") == ["posted_at", "-journal_entry__entry_no", "id"]


@pytest.mark.django_db
def test_listing_lines_raises_no_unordered_pagination_warning(api, owner):
    api.force_authenticate(user=owner)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UnorderedObjectListWarning)
        assert api.get("/api/v1/ledger/lines/").status_code == 200
