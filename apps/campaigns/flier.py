"""
Share fliers: a 1080x1350 PNG (4:5 - shown in full on WhatsApp status and
Instagram) in the brand colours, with the group price, progress, deadline and a
QR code that opens the campaign - with the sharer's referral code when given.

draw_flier() is pure (no Django), so the layout can be rendered and checked on
its own; render_flier_png() in services.py gathers a campaign's data for it.
Fonts are bundled (DejaVu, apps/common/assets/fonts) so the server
never falls back to a tiny bitmap font.
"""
from io import BytesIO
from pathlib import Path

from apps.common.qr import qr_image, qr_matrix

# Shared with the receipt PDF (apps/common/assets/fonts, DejaVu - see LICENSE-DejaVu.txt).
FONTS = Path(__file__).resolve().parents[1] / "common" / "assets" / "fonts"
NAVY, MARIGOLD, WHITE = (15, 28, 51), (242, 178, 51), (255, 255, 255)
MUTED, TRACK, INK_MUTED = (176, 188, 210), (42, 58, 88), (84, 98, 124)
W, H, M = 1080, 1350, 80


def _font(size, bold=True):
    from PIL import ImageFont
    return ImageFont.truetype(str(FONTS / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


def _wrap(d, text, fnt, max_w, max_lines):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if d.textlength(trial, font=fnt) <= max_w:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and d.textlength(lines[-1] + "…", font=fnt) > max_w:
            lines[-1] = lines[-1][:-1].rstrip()
        lines[-1] += "…"
    return lines


def _mark(d, x, y, unit):
    """The "E": a spine and three bars stepping down (18:14:10)."""
    bar, gap, r = unit * 4.5, unit * 2.25, unit * 1.25
    d.rounded_rectangle([x, y, x + bar, y + unit * 18], radius=r, fill=MARIGOLD)
    for i, w in enumerate((18, 14, 10)):
        top = y + i * (bar + gap)
        d.rounded_rectangle([x, top, x + unit * w, top + bar], radius=r, fill=MARIGOLD)


def draw_flier(*, title, price_ghs, joined, target, closes, link, display_link):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)

    # Brand
    _mark(d, M, 72, 4)
    word = _font(46)
    d.text((M + 96, 84), "Ekato", font=word, fill=WHITE)
    d.text((M + 96 + d.textlength("Ekato", font=word), 84), "store", font=word, fill=MARIGOLD)

    # What it is
    y = 214
    d.text((M, y), f"GROUP BUY  ·  CLOSES {closes.upper()}", font=_font(28), fill=MARIGOLD)
    y += 58
    tf = _font(68)
    for line in _wrap(d, title, tf, W - 2 * M, 3):
        d.text((M, y), line, font=tf, fill=WHITE)
        y += 82

    # Price
    if price_ghs is not None:
        y += 34
        d.text((M, y), "Group price", font=_font(32, bold=False), fill=MUTED)
        y += 46
        amount = f"GHS {price_ghs:,.2f}" if float(price_ghs) % 1 else f"GHS {price_ghs:,.0f}"
        unit_f = _font(36, bold=False)
        size = 108                     # shrink only when price + "per unit" won't fit the width
        while size > 66 and d.textlength(amount, font=_font(size)) + 18 + d.textlength("per unit", font=unit_f) > W - 2 * M:
            size -= 6
        pf = _font(size)
        d.text((M, y + (108 - size) // 2), amount, font=pf, fill=WHITE)
        d.text((M + d.textlength(amount, font=pf) + 18, y + 58), "per unit", font=unit_f, fill=MUTED)
        y += 138

    # Progress
    y += 26
    left = max(0, target - joined) if target else 0
    d.text((M, y), f"{joined} of {target} joined", font=_font(40), fill=WHITE)
    note = f"{left} to go" if left else ("Target reached" if target else "")
    if note:
        nf = _font(40)
        d.text((W - M - d.textlength(note, font=nf), y), note, font=nf, fill=MARIGOLD)
    y += 64
    d.rounded_rectangle([M, y, W - M, y + 26], radius=13, fill=TRACK)
    pct = min(1.0, joined / target) if target else 0.0
    if pct > 0:
        d.rounded_rectangle([M, y, M + max(26, int((W - 2 * M) * pct)), y + 26], radius=13, fill=MARIGOLD)

    # Scan to join
    top, bottom = H - 80 - 340, H - 80
    d.rounded_rectangle([M, top, W - M, bottom], radius=36, fill=WHITE)
    # A whole number of pixels per module (crisp, even squares), centred in a 280px slot.
    modules = len(qr_matrix(link)) + 4
    box = max(4, 280 // modules)
    code = qr_image(link, box=box, border=2, dark=NAVY)
    off = (280 - code.width) // 2
    img.paste(code, (M + 30 + off, top + 30 + off))
    tx, tw = M + 30 + 280 + 40, W - M - (M + 30 + 280 + 40) - 30
    ty = top + 52
    d.text((tx, ty), "Scan to join", font=_font(50), fill=NAVY)
    ty += 72
    for line in _wrap(d, display_link, _font(30, bold=False), tw, 2):
        d.text((tx, ty), line, font=_font(30, bold=False), fill=NAVY)
        ty += 40
    ty += 16
    for line in _wrap(d, "Duty included. Full refund if the group doesn’t fill.", _font(27, bold=False), tw, 3):
        d.text((tx, ty), line, font=_font(27, bold=False), fill=INK_MUTED)
        ty += 37

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
