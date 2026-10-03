"""
Branded Ekatostore emails: one layout, built from a few blocks, rendered to
both HTML and plain text (sending both helps deliverability).

Pure Python - no Django - so it's easy to test and to preview
(`python manage.py preview_emails`).

    html, text = render(
        title="Reset your password",
        preheader="Choose a new password - this link works once, for 30 minutes.",
        blocks=[p("We got a request…"), button("Choose a new password", url), note("Didn't ask?…")],
        footer=Footer(reason="…", help_url="https://ekatostore.com/support"),
    )

Email-client rules followed here: tables for layout, inline styles on every
element (a <style> block only for dark mode and phones, which clients that
support it apply), no SVG and no remote images - the "E" mark is drawn with
table cells, so it shows even when images are blocked.
"""
from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field

# ---- Brand (matches the landing page tokens) --------------------------------
PAPER = "#f7f6f2"
SURFACE = "#ffffff"
RAISED = "#f0eee8"
BORDER = "#e4e0d6"
INK = "#0b1324"
MUTED = "#4b5362"
FAINT = "#8a8f99"
HARBOUR = "#0f1c33"
MARIGOLD = "#f2b233"
LINK = "#1d4ed8"
WARN_BG, WARN_FG, WARN_BORDER = "#fef3c7", "#92400e", "#fde68a"

FONT = "'IBM Plex Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "'IBM Plex Mono',SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
BRAND = "Ekatostore"


# ---- Blocks -----------------------------------------------------------------
@dataclass
class P:
    text: str
    small: bool = False


@dataclass
class Code:
    value: str
    caption: str = ""


@dataclass
class Button:
    label: str
    url: str


@dataclass
class Details:
    rows: list
    title: str = ""


@dataclass
class Items:
    """Receipt lines: (description, detail, amount); totals: (label, amount, is_total)."""
    lines: list
    totals: list = field(default_factory=list)


@dataclass
class Note:
    text: str
    tone: str = "info"  # info | warn


@dataclass
class Divider:
    pass


def p(text: str, small: bool = False) -> P:
    return P(text, small)


def code(value: str, caption: str = "") -> Code:
    return Code(value, caption)


def button(label: str, url: str) -> Button:
    return Button(label, url)


def details(rows, title: str = "") -> Details:
    """Label/value rows; rows with an empty value are left out."""
    return Details([(str(a), str(b)) for a, b in rows if b not in (None, "")], title)


def items(lines, totals=()) -> Items:
    return Items(list(lines), list(totals))


def note(text: str, tone: str = "info") -> Note:
    return Note(text, tone)


def divider() -> Divider:
    return Divider()


@dataclass
class Footer:
    """Why they got it, where to get help, who sent it."""
    reason: str
    help_url: str = ""
    help_label: str = "Help and support"
    contact: str = ""          # e.g. "WhatsApp 024 123 4567, help@ekatostore.co"
    address: str = ""          # company address, if set
    manage_url: str = ""       # notification settings, for customer notifications
    manage_label: str = "Email settings"


# ---- Helpers ----------------------------------------------------------------
_URL = re.compile(r"(https?://[^\s<]+[^\s<.,;:!?)\]'\"])")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _inline(text: str) -> str:
    """Escape, then **bold** and bare URLs as links."""
    s = _html.escape(text)
    s = _BOLD.sub(rf'<strong class="ink" style="color:{INK};font-weight:600">\1</strong>', s)
    s = _URL.sub(rf'<a class="lnk" href="\1" style="color:{LINK};text-decoration:underline;word-break:break-all">\1</a>', s)
    return s.replace("\n", "<br>")


def _plain(text: str) -> str:
    return _BOLD.sub(r"\1", text)


def logo_mark(size: int = 40, colour: str = MARIGOLD) -> str:
    """
    The Ekatostore "E" - a spine and three bars stepping down (18:14:10 in the
    logo, 2:1 bar-to-gap) - drawn with table cells so it renders everywhere,
    images on or off.
    """
    bar = round(size / 4)
    gap = round(size / 8)
    height = bar * 3 + gap * 2
    spine = bar
    widths = [size, round(size * 14 / 18), round(size * 10 / 18)]
    r = max(2, round(size / 13))

    def row(width: int, h: int, radius: str, rest: int) -> str:
        cell = (f'<td width="{width}" height="{h}" bgcolor="{colour}" style="width:{width}px;height:{h}px;'
                f'background:{colour};border-radius:{radius};font-size:0;line-height:0;mso-line-height-rule:exactly">&nbsp;</td>')
        if rest:
            cell += (f'<td width="{rest}" height="{h}" style="width:{rest}px;height:{h}px;font-size:0;line-height:0;'
                     f'mso-line-height-rule:exactly">&nbsp;</td>')
        return (f'<tr><td style="padding:0;font-size:0;line-height:0"><table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                f'style="border-collapse:separate"><tr>{cell}</tr></table></td></tr>')

    rows = [
        row(widths[0], bar, f"{r}px {r}px {r}px 0", 0),
        row(spine, gap, "0", size - spine),
        row(widths[1], bar, f"0 {r}px {r}px 0", size - widths[1]),
        row(spine, gap, "0", size - spine),
        row(widths[2], bar, f"0 {r}px {r}px {r}px", size - widths[2]),
    ]
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="{size}" height="{height}" '
            f'style="border-collapse:collapse;width:{size}px" aria-hidden="true">{"".join(rows)}</table>')


# ---- Block → HTML / text ------------------------------------------------------
def _block_html(b) -> str:
    if isinstance(b, P):
        size, lh, colour = ("13px", "20px", FAINT) if b.small else ("15px", "24px", MUTED)
        return (f'<tr><td class="muted" style="padding:0 0 16px;font:400 {size}/{lh} {FONT};color:{colour}">'
                f"{_inline(b.text)}</td></tr>")
    if isinstance(b, Code):
        cap = (f'<div class="muted" style="margin-top:10px;font:400 13px/18px {FONT};color:{FAINT}">{_html.escape(b.caption)}</div>'
               if b.caption else "")
        return (f'<tr><td style="padding:4px 0 20px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                f'<tr><td class="raised" align="center" bgcolor="{RAISED}" style="background:{RAISED};border-radius:14px;padding:22px 16px">'
                f'<div class="ink" style="font:600 34px/40px {MONO};letter-spacing:10px;color:{INK};padding-left:10px">{_html.escape(b.value)}</div>'
                f"{cap}</td></tr></table></td></tr>")
    if isinstance(b, Button):
        url = _html.escape(b.url, quote=True)
        return (f'<tr><td style="padding:6px 0 12px"><table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td class="btn" bgcolor="{INK}" style="background:{INK};border-radius:10px">'
                f'<a class="btn-a" href="{url}" target="_blank" style="display:inline-block;padding:14px 26px;font:600 15px/20px {FONT};'
                f'color:#ffffff;text-decoration:none;border-radius:10px">{_html.escape(b.label)}</a>'
                f"</td></tr></table></td></tr>"
                f'<tr><td class="muted" style="padding:0 0 20px;font:400 12px/18px {FONT};color:{FAINT}">'
                f"Button not working? Paste this link into your browser:<br>"
                f'<a class="lnk" href="{url}" style="color:{LINK};text-decoration:underline;word-break:break-all">{_html.escape(b.url)}</a></td></tr>')
    if isinstance(b, Details):
        head = (f'<tr><td colspan="2" class="ink" style="padding:0 0 8px;font:600 13px/18px {FONT};color:{INK}">{_html.escape(b.title)}</td></tr>'
                if b.title else "")
        rows = "".join(
            f'<tr><td class="muted rule" valign="top" style="padding:10px 12px 10px 0;border-top:1px solid {BORDER};'
            f'font:400 14px/20px {FONT};color:{FAINT};white-space:nowrap">{_html.escape(k)}</td>'
            f'<td class="ink rule" align="right" valign="top" style="padding:10px 0;border-top:1px solid {BORDER};'
            f'font:500 14px/20px {FONT};color:{INK}">{_inline(v)}</td></tr>'
            for k, v in b.rows
        )
        return (f'<tr><td style="padding:4px 0 20px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                f"{head}{rows}</table></td></tr>")
    if isinstance(b, Items):
        lines = "".join(
            f'<tr><td class="rule" valign="top" style="padding:12px 12px 12px 0;border-top:1px solid {BORDER}">'
            f'<div class="ink" style="font:600 15px/22px {FONT};color:{INK}">{_html.escape(d)}</div>'
            f'<div class="muted" style="font:400 13px/19px {FONT};color:{FAINT}">{_html.escape(meta)}</div></td>'
            f'<td class="ink rule" align="right" valign="top" style="padding:12px 0;border-top:1px solid {BORDER};'
            f'font:600 15px/22px {FONT};font-variant-numeric:tabular-nums;color:{INK};white-space:nowrap">{_html.escape(amount)}</td></tr>'
            for d, meta, amount in b.lines
        )
        totals = ""
        for i, (label, amount, strong) in enumerate(b.totals):
            top = f"border-top:1px solid {BORDER};" if (i == 0 or strong) else ""
            pad = "12px" if (i == 0 or strong) else "4px"
            weight, size, colour, cls = ("700", "16px", INK, "ink") if strong else ("400", "14px", MUTED, "muted")
            totals += (f'<tr><td class="{cls} rule" style="{top}padding:{pad} 12px 4px 0;font:{weight} {size}/22px {FONT};color:{colour}">'
                       f"{_html.escape(label)}</td>"
                       f'<td class="{cls} rule" align="right" style="{top}padding:{pad} 0 4px;font:{weight} {size}/22px {FONT};'
                       f'font-variant-numeric:tabular-nums;color:{colour};white-space:nowrap">{_html.escape(amount)}</td></tr>')
        return (f'<tr><td style="padding:4px 0 20px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                f"{lines}{totals}</table></td></tr>")
    if isinstance(b, Note):
        warn = b.tone == "warn"
        bg, fg, bd = (WARN_BG, WARN_FG, WARN_BORDER) if warn else (SURFACE, MUTED, BORDER)
        cls = "warn" if warn else "card muted rule"
        return (f'<tr><td style="padding:4px 0 20px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td class="{cls}" bgcolor="{bg}" style="background:{bg};border:1px solid {bd};border-radius:12px;padding:14px 16px;'
                f'font:400 14px/21px {FONT};color:{fg}">{_inline(b.text)}</td></tr></table></td></tr>')
    if isinstance(b, Divider):
        return (f'<tr><td style="padding:0 0 20px"><div class="rule" style="border-top:1px solid {BORDER};height:0;'
                f'line-height:0;font-size:0">&nbsp;</div></td></tr>')
    raise TypeError(f"Unknown email block: {b!r}")


def _block_text(b) -> str:
    if isinstance(b, P):
        return _plain(b.text)
    if isinstance(b, Code):
        return f"    {b.value}" + (f"\n    ({b.caption})" if b.caption else "")
    if isinstance(b, Button):
        return f"{b.label}:\n{b.url}"
    if isinstance(b, Details):
        width = max((len(k) for k, _ in b.rows), default=0)
        head = f"{b.title}\n" if b.title else ""
        return head + "\n".join(f"{k.ljust(width)}  {_plain(v)}" for k, v in b.rows)
    if isinstance(b, Items):
        out = [f"{d} ({m})  {a}" for d, m, a in b.lines]
        out += [f"{label}: {a}" for label, a, _ in b.totals]
        return "\n".join(out)
    if isinstance(b, Note):
        return ("Important: " if b.tone == "warn" else "") + _plain(b.text)
    if isinstance(b, Divider):
        return "-" * 24
    raise TypeError(f"Unknown email block: {b!r}")


_CSS = f"""
:root {{ color-scheme: light dark; supported-color-schemes: light dark; }}
body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
@media (max-width: 600px) {{
  .px {{ padding-left: 22px !important; padding-right: 22px !important; }}
  .h1 {{ font-size: 22px !important; line-height: 28px !important; }}
}}
@media (prefers-color-scheme: dark) {{
  .bg {{ background: #0a0e14 !important; }}
  .card {{ background: #121823 !important; border-color: #232c3b !important; }}
  .ink {{ color: #eef1f5 !important; }}
  .muted {{ color: #9aa4b2 !important; }}
  .raised {{ background: #18202d !important; border-color: #18202d !important; }}
  .rule {{ border-color: #232c3b !important; }}
  .warn {{ background: #2a2210 !important; color: #fcd34d !important; border-color: #4a3a12 !important; }}
  .hdr {{ background: #182a4d !important; }}
  .lnk {{ color: #93c5fd !important; }}
  .btn {{ background: {MARIGOLD} !important; }}
  .btn-a {{ color: {HARBOUR} !important; }}
}}
"""


def render(*, title: str, blocks: list, footer: Footer, preheader: str = "") -> tuple:
    """→ (html, text)."""
    body = "".join(_block_html(b) for b in blocks)
    pre = _html.escape(preheader)
    # Pad the preheader so inboxes don't pull body text into the preview line.
    filler = "&#8199;&#65279;&#847; " * 40

    foot = [f'<p class="muted" style="margin:0 0 8px;font:400 12px/18px {FONT};color:{FAINT}">{_inline(footer.reason)}</p>']
    links = []
    if footer.help_url:
        links.append(f'<a class="muted" href="{_html.escape(footer.help_url, quote=True)}" style="color:{MUTED};text-decoration:underline">{_html.escape(footer.help_label)}</a>')
    if footer.manage_url:
        links.append(f'<a class="muted" href="{_html.escape(footer.manage_url, quote=True)}" style="color:{MUTED};text-decoration:underline">{_html.escape(footer.manage_label)}</a>')
    if links or footer.contact:
        bits = links + ([_html.escape(footer.contact)] if footer.contact else [])
        foot.append(f'<p class="muted" style="margin:0 0 8px;font:400 12px/18px {FONT};color:{FAINT}">{" &nbsp;|&nbsp; ".join(bits)}</p>')
    foot.append(f'<p class="muted" style="margin:0;font:400 12px/18px {FONT};color:{FAINT}">{BRAND}'
                f'{(", " + _html.escape(footer.address)) if footer.address else ""}</p>')

    html_doc = f"""<!doctype html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{_html.escape(title)}</title>
<style>{_CSS}</style>
</head>
<body class="bg" style="margin:0;padding:0;background:{PAPER};word-spacing:normal">
<div style="display:none;max-height:0;max-width:0;overflow:hidden;opacity:0;mso-hide:all;font-size:1px;line-height:1px;color:{PAPER}">{pre}{filler}</div>
<table role="presentation" class="bg" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{PAPER}" style="background:{PAPER}">
<tr><td align="center" style="padding:32px 12px 40px">
  <table role="presentation" class="card" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{SURFACE}"
         style="max-width:560px;background:{SURFACE};border:1px solid {BORDER};border-radius:16px;border-collapse:separate">
    <tr><td bgcolor="{HARBOUR}" class="px hdr" style="background:{HARBOUR};padding:22px 32px;border-radius:15px 15px 0 0">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
        <td valign="middle" style="padding:0 12px 0 0">{logo_mark(28)}</td>
        <td valign="middle" style="font:700 19px/24px {FONT};color:#ffffff;letter-spacing:-0.3px">{BRAND}</td>
      </tr></table>
    </td></tr>
    <tr><td class="px" style="padding:32px 32px 12px">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
        <tr><td class="ink h1" style="padding:0 0 14px;font:600 24px/31px {FONT};color:{INK};letter-spacing:-0.3px">{_html.escape(title)}</td></tr>
        {body}
      </table>
    </td></tr>
  </table>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px">
    <tr><td class="px" style="padding:20px 32px 0">{"".join(foot)}</td></tr>
  </table>
</td></tr>
</table>
</body>
</html>"""

    text_parts = [title, "=" * len(title), ""]
    for b in blocks:
        text_parts += [_block_text(b), ""]
    text_parts += ["--", _plain(footer.reason)]
    if footer.help_url:
        text_parts.append(f"{footer.help_label}: {footer.help_url}")
    if footer.manage_url:
        text_parts.append(f"{footer.manage_label}: {footer.manage_url}")
    if footer.contact:
        text_parts.append(footer.contact)
    text_parts.append(BRAND + (f", {footer.address}" if footer.address else ""))
    return html_doc, "\n".join(text_parts).strip() + "\n"


def html_from_text(subject: str, body: str, footer: Footer | None = None) -> str:
    """Notification templates are plain text in Ops: same words, branded layout."""
    paras = [p(b.strip()) for b in re.split(r"\n\s*\n", body or "") if b.strip()]
    html_doc, _ = render(
        title=subject or BRAND,
        blocks=paras,
        preheader=(body or "").strip().split("\n")[0][:140],
        footer=footer or Footer(reason=f"You’re getting this because you have an {BRAND} account."),
    )
    return html_doc
