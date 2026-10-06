"""Smarter shop search: any word order, local words, typos fixed (and said so)."""
import pytest
from django.core.cache import cache

URL = "/api/v1/shop/campaigns/"


@pytest.fixture
def shelf(campaign_factory):
    cache.clear()
    made = {}
    for code, title in (("SR01", "Hisense Refrigerator 150L"), ("SR02", "Samsung Galaxy A15 Mobile Phone"),
                        ("SR03", "Midea Split Air Conditioner 1.5HP"), ("SR04", "Apple MacBook Air 13")):
        c = campaign_factory(code, moq=10)
        c.title = title
        c.save(update_fields=["title"])
        c.product.title = title
        c.product.save(update_fields=["title"])
        made[code] = c
    return made


def titles(api, q):
    data = api.get(URL, {"search": q}).json()
    return {r["title"] for r in data["results"]}, data.get("search_corrected")


@pytest.mark.django_db
def test_local_words_find_the_product(api, shelf):
    assert "Hisense Refrigerator 150L" in titles(api, "fridge")[0]
    assert "Midea Split Air Conditioner 1.5HP" in titles(api, "aircon")[0]
    assert "Samsung Galaxy A15 Mobile Phone" in titles(api, "smartphone")[0]


@pytest.mark.django_db
def test_any_word_order(api, shelf):
    assert titles(api, "galaxy samsung")[0] == {"Samsung Galaxy A15 Mobile Phone"}


@pytest.mark.django_db
def test_short_words_match_whole_words_only(api, shelf):
    found, _ = titles(api, "ac")
    assert "Midea Split Air Conditioner 1.5HP" in found          # via "air conditioner"
    assert "Apple MacBook Air 13" not in found                   # "ac" inside "macbook" doesn't count


@pytest.mark.django_db
def test_typos_are_fixed_and_said(api, shelf):
    found, corrected = titles(api, "refrigirator")
    assert "Hisense Refrigerator 150L" in found and corrected == "refrigerator"


@pytest.mark.django_db
def test_exact_matches_are_not_corrected(api, shelf):
    assert titles(api, "hisense")[1] is None
