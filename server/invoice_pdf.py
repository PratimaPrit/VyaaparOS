from datetime import date
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from .billing import line_total

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def amount(paise):
    return f"{Decimal(paise) / 100:,.2f}"


def display_date(value):
    return date.fromisoformat(value).strftime("%d %b %Y") if value else "Not recorded"


def invoice_pdf(invoice, shop_name, today):
    output = BytesIO()
    seller = invoice.get("seller") or shop_name
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=48,
        bottomMargin=52,
        title=f"Invoice {invoice['id']}",
        author=seller,
    )
    ink = colors.HexColor("#1d3d32")
    muted = colors.HexColor("#51675e")
    pale = colors.HexColor("#edf3eb")
    line = colors.HexColor("#d8e1d9")

    def label(value, size=10, bold=False, color=ink):
        style = ParagraphStyle(
            "field",
            fontName="Helvetica-Bold" if bold else "Helvetica",
            fontSize=size,
            leading=size * 1.35,
            textColor=color,
        )
        return Paragraph(escape(str(value)), style)

    def grid(rows, widths, rules=(), repeat=0):
        return Table(
            rows,
            colWidths=widths,
            repeatRows=repeat,
            hAlign="LEFT",
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TEXTCOLOR", (0, 0), (-1, -1), ink),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    *rules,
                ]
            ),
        )

    balance = invoice["balance"]
    status = (
        "Settled"
        if balance == 0
        else "Overdue"
        if invoice["due"] < today.isoformat()
        else "Open"
    )
    width = document.width - 12  # Account for the frame padding.
    story = [
        label(seller, 15, True),
        Spacer(1, 14),
        label("Invoice", 32, True),
        label(invoice["id"], 13, color=muted),
        Spacer(1, 22),
        grid(
            [
                [
                    label("BILL TO", 9, True, muted),
                    label("INVOICE DATE", 9, True, muted),
                    label("DUE DATE", 9, True, muted),
                ],
                [
                    label(invoice["name"], 14, True),
                    label(display_date(invoice.get("issued"))),
                    label(display_date(invoice["due"])),
                ],
                [
                    label(f"Customer ID  {invoice['customer']}", 9),
                    "",
                    label(status, 10, True),
                ],
            ],
            [width * 0.44, width * 0.28, width * 0.28],
            [
                ("BACKGROUND", (0, 0), (-1, -1), pale),
                ("BOTTOMPADDING", (0, 0), (-1, 1), 1),
            ],
        ),
        Spacer(1, 24),
        label("Purchase details", 14, True),
        Spacer(1, 8),
    ]
    items = invoice.get("items")
    totals = []
    if items:
        rows = [["Item and pack size", "Qty", "Unit price (INR)", "Amount (INR)"]]
        total = 0
        for item in items:
            qty, rate, unit = item["quantity"], item["unit_paise"], item.get("unit")
            subtotal = line_total(item)
            total += subtotal
            description = [label(item["description"], 11, True)]
            if item.get("pack"):
                description.append(label(item["pack"], 9, color=muted))
            rows.append(
                [
                    description,
                    f"{qty:g} {unit}" if unit else str(qty),
                    amount(rate) + (f" / {unit}" if unit else ""),
                    amount(subtotal),
                ]
            )
        story.append(
            grid(
                rows,
                [width * 0.43, width * 0.09, width * 0.24, width * 0.24],
                [
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, 0), 9),
                    ("BACKGROUND", (0, 0), (-1, 0), ink),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.5, line),
                ],
                repeat=1,
            )
        )
        totals.append(["Invoice total", "INR " + amount(total)])
        if (invoice.get("sample") or invoice.get("source") == "capture") and 0 <= balance <= total:
            totals.append(
                ["Payments / credits applied", "INR " + amount(total - balance)]
            )
    else:
        story.append(
            label("The original ledger entry has no item breakdown.", color=muted)
        )
    totals.append(["Balance due", "INR " + amount(balance)])
    summary = grid(
        totals,
        [width * 0.57, width * 0.43],
        [
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("BACKGROUND", (0, -1), (-1, -1), pale),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, -1), (-1, -1), 13),
        ],
    )
    story.append(KeepTogether([Spacer(1, 14), summary]))

    def footer(canvas, doc):
        canvas.setStrokeColor(line)
        canvas.line(48, 44, A4[0] - 48, 44)
        canvas.setFillColor(muted)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(
            48,
            29,
            "VyapaarOS sample invoice"
            if invoice.get("sample")
            else "VyapaarOS invoice",
        )
        canvas.drawRightString(A4[0] - 48, 29, f"{invoice['id']}   /   Page {doc.page}")

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
