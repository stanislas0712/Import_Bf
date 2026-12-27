"""Factures : émises une fois, au moment où la commande est payée (paiement unique, § 5).

Numérotation continue par année, sans trou ni doublon : « FA-2026-000123 ». Le contenu est
copié à l'émission (voir Invoice) ; le PDF est produit à la demande à partir de cette copie,
il est donc toujours identique.
"""

from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from fpdf import FPDF

from .models import Invoice, InvoiceCounter, Order

FONTS = Path(__file__).resolve().parent / "polices"
FONT = "Inter"


def _seller() -> dict:
    return {key: str(value) for key, value in settings.INVOICE_SELLER.items()}


def _paid_with(order: Order) -> list[dict]:
    from apps.paiements import services as payments
    from apps.paiements.models import Payment

    rows = [
        {
            "label": f"{p.get_operator_display()} · réf. {p.reference}",
            "date": timezone.localtime(p.paid_at or p.updated_at).strftime("%d/%m/%Y %H:%M"),
            "amount": p.amount_xof,
        }
        for p in order.payments.filter(status=Payment.Status.SUCCEEDED, credited=False)
        .exclude(kind=Payment.Kind.REFUND)
        .order_by("created_at")
    ]
    credit = payments.credit_used(order, Payment.Kind.ORDER)
    if credit > 0:
        rows.append({"label": "Avoir", "date": "", "amount": credit})
    return rows


def _content(order: Order, number: str, issued_at) -> dict:
    client = order.client
    return {
        "number": number,
        "issued_at": timezone.localtime(issued_at).strftime("%d/%m/%Y"),
        "order": {"number": order.number, "date": timezone.localtime(order.created_at).strftime("%d/%m/%Y")},
        "seller": _seller(),
        "client": {"name": client.get_full_name() or order.contact_name, "phone": client.phone},
        "delivery": {
            "method": order.get_delivery_method_display(),
            "contact": f"{order.contact_name} · {order.contact_phone}",
            "address": order.address,
        },
        "lines": [
            {
                "name": item.product_name,
                "variant": item.variant_label,
                "quantity": item.quantity,
                "unit": item.unit_price_xof,
                "total": item.line_total_xof,
            }
            for item in order.items.order_by("pk")
        ],
        "subtotal": order.subtotal_xof,
        "delivery_fee": order.delivery_fee_xof,
        "total": order.total_xof,
        "paid_with": _paid_with(order),
    }


@transaction.atomic
def issue(order: Order) -> Invoice:
    """Émet la facture de la commande (sans effet si elle existe déjà)."""
    existing = Invoice.objects.filter(order=order).first()
    if existing:
        return existing
    now = timezone.now()
    counter, _ = InvoiceCounter.objects.select_for_update().get_or_create(year=now.year)
    counter.last += 1
    counter.save(update_fields=["last"])
    number = f"FA-{now.year}-{counter.last:06d}"
    return Invoice.objects.create(
        number=number,
        order=order,
        issued_at=now,
        total_xof=order.total_xof,
        content=_content(order, number, now),
    )


# --- PDF -------------------------------------------------------------------------------------


def fcfa(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " FCFA"


class _Pdf(FPDF):
    def __init__(self, footer_text: str):
        super().__init__(format="A4")
        self.footer_text = footer_text
        self.add_font(FONT, "", str(FONTS / "Inter-Regular.ttf"))
        self.add_font(FONT, "B", str(FONTS / "Inter-Bold.ttf"))
        self.set_auto_page_break(auto=True, margin=22)
        self.set_margins(18, 18, 18)

    def footer(self):
        self.set_y(-16)
        self.set_font(FONT, "", 7.5)
        self.set_text_color(110, 110, 110)
        self.multi_cell(0, 3.6, self.footer_text, align="C")
        self.set_y(-8)
        self.cell(0, 4, f"Page {self.page_no()}/{{nb}}", align="R")


def _safe(text: str) -> str:
    """Remplace les caractères absents de la police (noms en chinois, symboles rares)."""
    text = str(text or "").replace(" ", " ").replace(" ", " ")
    return "".join(ch if ch.isascii() or ch in _SUPPORTED else "?" for ch in text)


def _supported() -> frozenset:
    from fontTools.ttLib import TTFont

    return frozenset(chr(code) for code in TTFont(FONTS / "Inter-Regular.ttf").getBestCmap())


_SUPPORTED = _supported()


def render_pdf(invoice: Invoice) -> bytes:
    c = invoice.content
    seller = c["seller"]
    legal = " · ".join(
        part
        for part in (
            seller.get("name"),
            seller.get("address"),
            f"IFU {seller['ifu']}" if seller.get("ifu") else "",
            f"RCCM {seller['rccm']}" if seller.get("rccm") else "",
        )
        if part
    )
    pdf = _Pdf(_safe(legal))
    pdf.alias_nb_pages()
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    # En-tête : vendeur à gauche, facture à droite.
    top = pdf.get_y()
    pdf.set_font(FONT, "B", 16)
    pdf.set_text_color(194, 78, 0)
    pdf.cell(width / 2, 8, _safe(seller.get("name", "")))
    pdf.set_text_color(20, 20, 20)
    pdf.set_font(FONT, "B", 16)
    pdf.cell(width / 2, 8, "FACTURE", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    seller_lines = [seller.get("address", ""), seller.get("phone", ""), seller.get("email", "")]
    right_lines = [
        f"N° {c['number']}",
        f"Date : {c['issued_at']}",
        f"Commande {c['order']['number']} du {c['order']['date']}",
    ]
    for left, right in zip(seller_lines, right_lines, strict=True):
        pdf.cell(width / 2, 5, _safe(left))
        pdf.cell(width / 2, 5, _safe(right), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(max(pdf.get_y(), top + 26) + 4)

    # Client et remise.
    pdf.set_font(FONT, "B", 9)
    pdf.cell(width / 2, 5, "Client")
    pdf.cell(width / 2, 5, "Remise", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    delivery = c["delivery"]
    left = [c["client"]["name"], c["client"]["phone"], ""]
    right = [delivery["method"], delivery["contact"], delivery["address"]]
    for a, b in zip(left, right, strict=True):
        pdf.cell(width / 2, 5, _safe(a))
        pdf.cell(width / 2, 5, _safe(b), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Lignes.
    cols = (width * 0.52, width * 0.12, width * 0.18, width * 0.18)
    pdf.set_fill_color(255, 243, 235)
    pdf.set_font(FONT, "B", 9)
    for label, col, align in zip(
        ("Désignation", "Qté", "Prix unitaire", "Montant"), cols, ("L", "R", "R", "R"), strict=True
    ):
        pdf.cell(col, 7, label, align=align, fill=True)
    pdf.ln(7)
    pdf.set_font(FONT, "", 9)
    for line in c["lines"]:
        name = line["name"] + (f" ({line['variant']})" if line["variant"] else "")
        y = pdf.get_y()
        pdf.multi_cell(cols[0], 5.5, _safe(name), new_x="RIGHT", new_y="TOP")
        height = max(pdf.get_y(), y + 5.5) - y
        row_bottom = pdf.get_y()
        pdf.set_xy(pdf.l_margin + cols[0], y)
        pdf.cell(cols[1], 5.5, str(line["quantity"]), align="R")
        pdf.cell(cols[2], 5.5, fcfa(line["unit"]), align="R")
        pdf.cell(cols[3], 5.5, fcfa(line["total"]), align="R")
        pdf.set_y(max(row_bottom, y + height) + 1)
        pdf.set_draw_color(230, 230, 230)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + width, pdf.get_y())
        pdf.ln(1)

    # Totaux.
    pdf.ln(2)
    label_w, amount_w = width * 0.8, width * 0.2
    for label, amount in (("Sous-total", c["subtotal"]), ("Livraison à domicile", c["delivery_fee"])):
        if label.startswith("Livraison") and not amount:
            continue
        pdf.cell(label_w, 6, label, align="R")
        pdf.cell(amount_w, 6, fcfa(amount), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "B", 11)
    pdf.cell(label_w, 8, "Total payé", align="R")
    pdf.cell(amount_w, 8, fcfa(c["total"]), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 8.5)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(
        0,
        4.5,
        "Paiement unique : prix d'achat, transport international, dédouanement et transit inclus. "
        "Montants en francs CFA (XOF), toutes taxes comprises. Aucun autre paiement ne sera demandé.",
    )
    pdf.set_text_color(20, 20, 20)

    # Règlement.
    if c["paid_with"]:
        pdf.ln(3)
        pdf.set_font(FONT, "B", 9)
        pdf.cell(0, 6, "Règlement", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font(FONT, "", 9)
        for row in c["paid_with"]:
            pdf.cell(width * 0.55, 5, _safe(row["label"]))
            pdf.cell(width * 0.25, 5, row["date"])
            pdf.cell(width * 0.2, 5, fcfa(row["amount"]), align="R", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def pdf_response(invoice):
    """Réponse HTTP qui fait télécharger la facture au format PDF."""
    response = HttpResponse(render_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="facture-{invoice.number}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response
