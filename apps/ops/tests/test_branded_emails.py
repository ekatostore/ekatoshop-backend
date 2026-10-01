"""Branded emails: layout, content, escaping, and the real send paths."""
import pytest
from django.core import mail
from django.test import override_settings

from apps.common import emails
from apps.common.email_previews import render_all
from apps.common.email_render import MARIGOLD, Footer, button, p, render


def test_every_email_renders_branded_html_and_text():
    for name, (subject, html, text) in render_all().items():
        if name != "notification":   # notification subjects come from Ops templates
            assert "Ekatostore" in subject and "ekatostore " not in subject, name  # brand is title-cased
        assert MARIGOLD in html and 'aria-hidden="true"' in html, name            # the "E" mark (table cells)
        assert "<svg" not in html and "<img" not in html, name                   # nothing a mail app can block
        assert 'name="color-scheme" content="light dark"' in html, name
        assert text.strip() and "<" not in text.split("\n")[0], name


def test_user_input_is_escaped():
    html, text = render(title="Hi <b>", blocks=[p("Name: <script>alert(1)</script>"), button("Go", "https://x.test/?a=1&b=2")],
                        footer=Footer(reason="r"))
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert 'href="https://x.test/?a=1&amp;b=2"' in html
    assert "https://x.test/?a=1&b=2" in text


def test_codes_are_in_the_subject_preheader_and_body():
    e = emails.sign_in_code("482915")
    html, text = render(title=e.title, blocks=e.blocks, preheader=e.preheader, footer=Footer(reason="r"))
    assert "482915" in e.subject and "482915" in html and "482915" in text


def test_payment_method_names():
    assert emails.payment_method_label("mtn") == "MTN MoMo"
    assert emails.payment_method_label("vod") == "Telecel Cash"
    assert emails.payment_method_label("card") == "Card"


@pytest.mark.django_db
@override_settings(FRONTEND_STAFF_URL="http://localhost:3000")
def test_staff_reset_email_is_branded_and_links_to_ops(api, owner):
    mail.outbox.clear()
    api.post("/api/v1/auth/staff/password-reset/", {"email": owner.email}, format="json")
    assert len(mail.outbox) == 1
    m = mail.outbox[0]
    assert m.subject == "Reset your Ekatostore password"
    html = dict((mime, body) for body, mime in m.alternatives)["text/html"]
    assert "http://localhost:3000/ops/reset?token=" in html and "Choose a new password" in html
    assert "http://localhost:3000/ops/reset?token=" in m.body
