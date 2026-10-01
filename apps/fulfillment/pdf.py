"""Server-rendered purchase-order PDF (reportlab)."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _fmt(v, dp=2):
    return "-" if v is None else f"{v:,.{dp}f}"


def render_po_pdf(po, company=None):
    """Return the PO as PDF bytes. `company` defaults to the company settings."""
    if company is None:
        from apps.platform.services import get_settings
        company = get_settings("company")
    styles = getSampleStyleSheet()
    small = styles["Normal"].clone("small", fontSize=8.5, leading=11)
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Purchase order {po.code}")
    sup = po.supplier
    head = Table([[
        Paragraph(f"<b>{company.get('name') or 'ekatostore'}</b><br/>"
                  + "<br/>".join(x for x in [company.get("address", ""),
                                             f"TIN {company['tin']}" if company.get("tin") else "",
                                             company.get("email", ""), company.get("phone", "")]
                                 if x), small),
        Paragraph(f"<font size=16><b>PURCHASE ORDER</b></font><br/>{po.code}<br/>"
                  f"Issued {po.issued_at:%d %b %Y}", styles["Normal"]),
    ]], colWidths=[95 * mm, 79 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    supplier = Paragraph(
        "<b>Supplier</b><br/>" + "<br/>".join(x for x in [
            sup.company_name, sup.contact_person, ", ".join(filter(None, [sup.city, sup.country])),
            sup.email, sup.whatsapp_phone] if x), small)
    term_lines = [f"Incoterm: {po.incoterm or '-'}", f"Payment: {po.payment_terms or '-'}",
                  f"Deposit: {_fmt(po.deposit_pct, 0)}%"]
    if po.required_ship_date:
        term_lines.append(f"Ship by: {po.required_ship_date:%d %b %Y}")
    if po.eta:
        term_lines.append(f"ETA: {po.eta:%d %b %Y}")
    terms = Paragraph("<b>Terms</b><br/>" + "<br/>".join(term_lines), small)
    parties = Table([[supplier, terms]], colWidths=[95 * mm, 79 * mm])
    parties.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))

    rows = [["#", "Description", "Qty", "Unit (CNY)", "Amount (CNY)"]]
    for i, ln in enumerate(po.lines.all(), start=1):
        rows.append([str(i), Paragraph(ln.description or "", small), f"{ln.quantity:,}",
                     _fmt(ln.unit_cost_cny), _fmt(ln.amount_cny)])
    rows.append(["", "Total", f"{po.units:,}", "", _fmt(po.total_cny)])
    lines = Table(rows, colWidths=[10 * mm, 88 * mm, 20 * mm, 26 * mm, 30 * mm], repeatRows=1)
    lines.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.HexColor("#d1d5db")),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("LINEABOVE", (0, -1), (-1, -1), 0.75, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story = [head, Spacer(1, 8 * mm), parties, Spacer(1, 8 * mm), lines]
    if po.campaign_id:
        story += [Spacer(1, 4 * mm),
                  Paragraph(f"Reference: campaign #{po.campaign.code}", small)]
    doc.build(story)
    return buf.getvalue()
