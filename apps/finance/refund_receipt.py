"""Refund receipt (PDF) for a completed refund - same look as the order receipt."""
from io import BytesIO

from apps.orders.receipt_pdf import INK, LINE, MUTED, NAVY, _fonts, _mark, money, when


def build(refund):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    from .services import refund_destination
    _fonts()
    W, H = A4
    M = 48
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Refund {refund.code}")
    c.setAuthor("Ekatostore")
    _mark(c, M, H - 78, 36)
    c.setFillColorRGB(*NAVY)
    c.setFont("Eka-Bold", 20)
    c.drawString(M + 52, H - 66, "Ekatostore")
    c.setFont("Eka-Bold", 22)
    c.setFillColorRGB(*INK)
    c.drawRightString(W - M, H - 66, "Refund receipt")
    d = refund_destination(refund)
    o = refund.order
    rows = [
        ("Refund", refund.code),
        ("Order", o.code),
        ("Product", o.campaign.title[:70]),
        ("Customer", o.customer.full_name or ""),
        ("Amount refunded", money(refund.amount)),
        ("Paid to", f"{d.get('provider') or ''} {d.get('masked') or ''}".strip() or "-"),
        ("Requested", when(refund.created_at)),
        ("Completed", when(refund.completed_at)),
        ("Reference", (refund.transfer.reference if refund.transfer_id else "") or "-"),
    ]
    y = H - 130
    for label, value in rows:
        c.setFont("Eka", 10)
        c.setFillColorRGB(*MUTED)
        c.drawString(M, y, label)
        c.setFont("Eka-Bold" if label == "Amount refunded" else "Eka", 11)
        c.setFillColorRGB(*INK)
        c.drawRightString(W - M, y, str(value))
        c.setStrokeColorRGB(*LINE)
        c.line(M, y - 8, W - M, y - 8)
        y -= 28
    c.setFont("Eka", 8.5)
    c.setFillColorRGB(*MUTED)
    c.drawString(M, 48, "Card refunds can take a few working days to show on your statement - quote the reference to your bank.")
    c.drawString(M, 36, "We never ask you to send money to a personal number. Every payment happens in the Ekatostore app.")
    c.showPage()
    c.save()
    return buf.getvalue(), f"ekatostore-refund-{refund.code}.pdf"
