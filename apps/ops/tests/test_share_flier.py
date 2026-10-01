"""Buyers' share fliers: a branded PNG whose QR code carries the sharer's referral link."""
import pytest

from apps.campaigns.flier import FONTS
from apps.common.qr import qr_matrix

PNG = b"\x89PNG\r\n\x1a\n"


def test_qr_sizes_and_finder_patterns():
    assert len(qr_matrix("hi")) == 21                       # version 1
    m = qr_matrix("https://ekatostore.co/c/2002-hp-250-g9-laptop?ref=GXDCQVNC")
    assert len(m) == 33                                     # version 4
    for (x0, y0) in ((0, 0), (len(m) - 7, 0), (0, len(m) - 7)):   # the three corner squares
        assert all(m[y0][x0 + i] and m[y0 + 6][x0 + i] for i in range(7))
        assert m[y0 + 3][x0 + 3] and not m[y0 + 1][x0 + 1]
    with pytest.raises(ValueError):
        qr_matrix("x" * 200)


def test_fonts_are_bundled():
    assert (FONTS / "DejaVuSans.ttf").exists() and (FONTS / "DejaVuSans-Bold.ttf").exists()


@pytest.mark.django_db
def test_buyer_flier_is_a_png_with_the_referral_link(client, campaign_factory, monkeypatch):
    from apps.campaigns import services
    c = campaign_factory("FL01", moq=10)
    seen = {}
    real = services.render_flier_png

    def spy(campaign, link=None):
        seen["link"] = link
        return real(campaign, link=link)
    monkeypatch.setattr(services, "render_flier_png", spy)

    r = client.get(f"/api/v1/shop/campaigns/{c.id}/flier/?ref=gxdcqvnc")
    assert r.status_code == 200 and r["Content-Type"] == "image/png"
    assert r.content.startswith(PNG)
    assert "flier.png" in r["Content-Disposition"]
    assert seen["link"].endswith("?ref=GXDCQVNC")


@pytest.mark.django_db
def test_flier_ignores_a_malformed_ref(client, campaign_factory, monkeypatch):
    from apps.campaigns import services
    c = campaign_factory("FL02", moq=10)
    seen = {}
    monkeypatch.setattr(services, "render_flier_png", lambda campaign, link=None: seen.update(link=link) or PNG)
    client.get(f"/api/v1/shop/campaigns/{c.id}/flier/?ref=<script>alert(1)</script>")
    assert "?ref=" not in seen["link"]


@pytest.mark.django_db
def test_no_flier_for_campaigns_not_in_the_shop(client, campaign_factory):
    from apps.campaigns.enums import CampaignStatus
    c = campaign_factory("FL03", moq=10)
    c.status = CampaignStatus.DRAFT
    c.save(update_fields=["status"])
    assert client.get(f"/api/v1/shop/campaigns/{c.id}/flier/").status_code == 404
