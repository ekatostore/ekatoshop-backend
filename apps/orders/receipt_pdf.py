"""
The buyer's receipt as a branded A4 PDF: navy header with the Ekatostore mark,
seller and buyer blocks, the line item, totals, payment details and support
contacts. draw_receipt() is pure (no Django) so the layout can be rendered and
checked on its own; buyer.receipt_pdf() gathers the data for it.

Fonts are bundled DejaVu (apps/common/assets/fonts) - they include the cedi
sign and every character a Ghanaian name or address might use.
"""
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

FONTS = Path(__file__).resolve().parents[1] / "common" / "assets" / "fonts"
ACCRA = ZoneInfo("Africa/Accra")

NAVY = (15 / 255, 28 / 255, 51 / 255)
MARIGOLD = (242 / 255, 178 / 255, 51 / 255)
INK = (17 / 255, 24 / 255, 39 / 255)
MUTED = (100 / 255, 112 / 255, 135 / 255)
LINE = (226 / 255, 230 / 255, 238 / 255)
SOFT = (246 / 255, 247 / 255, 250 / 255)
GOOD = (21 / 255, 128 / 255, 61 / 255)
GOOD_BG = (220 / 255, 252 / 255, 231 / 255)
WHITE = (1, 1, 1)
HEADER_MUTED = (176 / 255, 188 / 255, 210 / 255)

_registered = False


def _fonts():
    global _registered
    if not _registered:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        pdfmetrics.registerFont(TTFont("Eka", str(FONTS / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("Eka-Bold", str(FONTS / "DejaVuSans-Bold.ttf")))
        _registered = True


def money(value) -> str:
    try:
        return f"GHS {Decimal(str(value)):,.2f}"
    except (InvalidOperation, TypeError, ValueError):
        return f"GHS {value}"


def when(dt) -> str:
    if not dt:
        return ""
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.astimezone(ACCRA)
    return f"{dt.day} {dt:%b %Y}, {dt:%H:%M}"


def _wrap(text, font, size, width):
    from reportlab.lib.utils import simpleSplit
    return simpleSplit(str(text or ""), font, size, width) or [""]


def _mark(c, x, y, unit):
    """The "E": a spine and three bars stepping down (18:14:10); (x, y) is the top-left."""
    bar, gap, r = unit * 4.5, unit * 2.25, unit * 1.25
    c.setFillColorRGB(*MARIGOLD)
    c.roundRect(x, y - unit * 18, bar, unit * 18, r, stroke=0, fill=1)
    for i, w in enumerate((18, 14, 10)):
        top = y - i * (bar + gap)
        c.roundRect(x, top - bar, unit * w, bar, r, stroke=0, fill=1)


def draw_receipt(r: dict, *, payment_label: str | None = None, support: dict | None = None, site: str = "ekatostore.com") -> bytes:
    """r: the dict from buyer.receipt(); support: {"email", "phone", "whatsapp"} (any may be blank)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    _fonts()
    support = support or {}
    W, H = A4
    M = 44
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    seller = r.get("seller") or {}
    c.setTitle(f"Receipt {r.get('number', '')}")
    c.setAuthor(seller.get("name") or "Ekatostore")

    # ---- Header band
    band = 112
    c.setFillColorRGB(*NAVY)
    c.rect(0, H - band, W, band, stroke=0, fill=1)
    _mark(c, M, H - 36, 2.2)
    c.setFont("Eka-Bold", 20)
    c.setFillColorRGB(*WHITE)
    c.drawString(M + 52, H - 66, "Ekato")
    c.setFillColorRGB(*MARIGOLD)
    c.drawString(M + 52 + c.stringWidth("Ekato", "Eka-Bold", 20), H - 66, "store")
    c.setFillColorRGB(*WHITE)
    c.setFont("Eka-Bold", 22)
    c.drawRightString(W - M, H - 52, "RECEIPT")
    c.setFont("Eka", 9.5)
    c.setFillColorRGB(*HEADER_MUTED)
    c.drawRightString(W - M, H - 70, str(r.get("number", "")))
    c.drawRightString(W - M, H - 84, f"Issued {when(r.get('issued_at'))}")

    # ---- Paid badge + document type
    y = H - band - 34
    paid = bool((r.get("payment") or {}).get("reference") or (r.get("payment") or {}).get("paid_at"))
    if paid:
        c.setFillColorRGB(*GOOD_BG)
        c.roundRect(M, y - 6, 52, 20, 10, stroke=0, fill=1)
        c.setFillColorRGB(*GOOD)
        c.setFont("Eka-Bold", 9)
        c.drawCentredString(M + 26, y, "PAID")
    c.setFillColorRGB(*MUTED)
    c.setFont("Eka", 8.5)
    c.drawRightString(W - M, y, str(r.get("document") or ""))

    # ---- From / Billed to
    y -= 36
    col = (W - 2 * M) / 2
    c.setFont("Eka-Bold", 8)
    c.setFillColorRGB(*MUTED)
    c.drawString(M, y, "FROM")
    c.drawString(M + col, y, "BILLED TO")
    y -= 16
    left = [(seller.get("name") or "Ekatostore", "Eka-Bold", 10.5, INK)]
    for line in _wrap(seller.get("address"), "Eka", 9, col - 16):
        if line:
            left.append((line, "Eka", 9, MUTED))
    if seller.get("tin"):
        left.append((f"TIN {seller['tin']}", "Eka", 9, MUTED))
    contact = " · ".join(v for v in (support.get("email"), support.get("phone")) if v)
    if contact:
        left.append((contact, "Eka", 9, MUTED))
    billed = r.get("billed_to") or {}
    right = [(billed.get("name") or "", "Eka-Bold", 10.5, INK)]
    for v in (billed.get("phone"), billed.get("email")):
        if v:
            right.append((v, "Eka", 9, MUTED))
    addr = billed.get("address")
    if isinstance(addr, dict):
        text = ", ".join(x for x in (addr.get("line1"), addr.get("area"), addr.get("city"), addr.get("region")) if x)
        for line in _wrap(text, "Eka", 9, col - 16):
            if line:
                right.append((line, "Eka", 9, MUTED))
    yy = y
    for text, font, size, colour in left:
        c.setFont(font, size)
        c.setFillColorRGB(*colour)
        c.drawString(M, yy, text)
        yy -= size + 5
    yr = y
    for text, font, size, colour in right:
        c.setFont(font, size)
        c.setFillColorRGB(*colour)
        c.drawString(M + col, yr, text)
        yr -= size + 5
    y = min(yy, yr) - 22

    # ---- Item table
    xs = {"item": M + 12, "qty": W - M - 232, "unit": W - M - 120, "amount": W - M - 12}
    c.setFillColorRGB(*SOFT)
    c.rect(M, y - 8, W - 2 * M, 24, stroke=0, fill=1)
    c.setFont("Eka-Bold", 8)
    c.setFillColorRGB(*MUTED)
    c.drawString(xs["item"], y, "ITEM")
    c.drawRightString(xs["qty"], y, "QTY")
    c.drawRightString(xs["unit"], y, "UNIT PRICE")
    c.drawRightString(xs["amount"], y, "AMOUNT")
    y -= 30
    for line in r.get("lines") or []:
        desc = _wrap(line.get("description"), "Eka-Bold", 10, xs["qty"] - xs["item"] - 40)[:3]
        top = y
        c.setFont("Eka-Bold", 10)
        c.setFillColorRGB(*INK)
        for i, d in enumerate(desc):
            c.drawString(xs["item"], y - i * 14, d)
        sub = " · ".join(x for x in (f"Group buy #{line['campaign_code']}" if line.get("campaign_code") else "", line.get("tier") or "") if x)
        y -= len(desc) * 14
        if sub:
            c.setFont("Eka", 8.5)
            c.setFillColorRGB(*MUTED)
            c.drawString(xs["item"], y, sub)
            y -= 14
        c.setFont("Eka", 10)
        c.setFillColorRGB(*INK)
        c.drawRightString(xs["qty"], top, str(line.get("qty", "")))
        c.drawRightString(xs["unit"], top, money(line.get("unit")))
        c.drawRightString(xs["amount"], top, money(line.get("total")))
        y -= 8
        c.setStrokeColorRGB(*LINE)
        c.setLineWidth(0.8)
        c.line(M, y, W - M, y)
        y -= 22

    # ---- Totals
    label_x, value_x = W - M - 220, W - M - 12
    goods = sum((Decimal(str(line.get("total") or 0)) for line in r.get("lines") or []), Decimal("0"))
    rows = [("Subtotal", money(goods)), ("Delivery", money(r.get("delivery") or 0))]
    try:
        wallet = Decimal(str(r.get("wallet_applied") or 0))
    except InvalidOperation:
        wallet = Decimal("0")
    if wallet > 0:
        rows.append(("Wallet credit", f"- {money(wallet)}"))
    c.setFont("Eka", 10)
    for label, value in rows:
        c.setFillColorRGB(*MUTED)
        c.drawString(label_x, y, label)
        c.setFillColorRGB(*INK)
        c.drawRightString(value_x, y, value)
        y -= 18
    y -= 4
    c.setStrokeColorRGB(*LINE)
    c.line(label_x, y + 8, W - M, y + 8)
    y -= 12
    c.setFont("Eka-Bold", 13)
    c.setFillColorRGB(*INK)
    c.drawString(label_x, y, "Total")
    c.drawRightString(value_x, y, money(r.get("total")))
    c.setFillColorRGB(*MARIGOLD)
    c.rect(label_x, y - 9, W - M - label_x, 2.5, stroke=0, fill=1)
    y -= 26
    vat = r.get("vat") or {}
    if vat:
        c.setFont("Eka", 8.5)
        c.setFillColorRGB(*MUTED)
        how = "included" if vat.get("included") else "added"
        c.drawRightString(value_x, y, f"VAT {vat.get('rate')}% {how}: {money(vat.get('amount') or 0)}")
        y -= 16

    # ---- Payment
    y -= 16
    pay = r.get("payment") or {}
    bits = [payment_label or pay.get("method"), f"ref {pay['reference']}" if pay.get("reference") else None, when(pay.get("paid_at"))]
    pay_line = " · ".join(b for b in bits if b)
    if pay_line:
        c.setFillColorRGB(*SOFT)
        c.roundRect(M, y - 22, W - 2 * M, 40, 8, stroke=0, fill=1)
        c.setFont("Eka-Bold", 8)
        c.setFillColorRGB(*MUTED)
        c.drawString(M + 14, y + 4, "PAYMENT")
        c.setFont("Eka", 10)
        c.setFillColorRGB(*INK)
        c.drawString(M + 14, y - 12, pay_line)
        y -= 46

    # ---- Notes
    y -= 6
    c.setFont("Eka", 9)
    c.setFillColorRGB(*MUTED)
    for line in _wrap(r.get("notes"), "Eka", 9, W - 2 * M):
        c.drawString(M, y, line)
        y -= 13

    # ---- Footer
    c.setStrokeColorRGB(*LINE)
    c.line(M, 64, W - M, 64)
    c.setFont("Eka", 8.5)
    c.setFillColorRGB(*MUTED)
    help_bits = [support.get("email"), f"WhatsApp {support['whatsapp']}" if support.get("whatsapp") else None]
    help_line = " · ".join(b for b in help_bits if b)
    c.drawString(M, 48, f"Questions about this order? {help_line}" if help_line else "Questions about this order? Chat with us from your order page.")
    c.drawRightString(W - M, 48, site)
    c.drawString(M, 36, "We never ask you to send money to a personal number. Every payment happens in the Ekatostore app.")

    c.showPage()
    c.save()
    return buf.getvalue()
