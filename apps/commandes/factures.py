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

from .models import CreditNote, CreditNoteCounter, Invoice, InvoiceCounter, Order

FONTS = Path(__file__).resolve().parent / "polices"
FONT = "Inter"


def _seller() -> dict:
    return {key: str(value) for key, value in settings.INVOICE_SELLER.items()}


def _payment_label(payment) -> str:
    """Libellé du règlement : moyen, notre référence et celle de l'opérateur (preuve)."""
    if payment.provider == "manual":
        return f"Encaissement manuel · preuve {payment.provider_reference}"
    label = f"{payment.get_operator_display() or 'Mobile Money'} · réf. {payment.reference}"
    # Référence de la transaction chez l'opérateur, donnée par la vérification serveur à serveur
    # (le jeton de paiement de l'initialisation n'est pas une preuve).
    check = (payment.raw_response or {}).get("check") or {}
    ref = str((check.get("data") or {}).get("operator_id") or "")[:100]
    if ref:
        label += f" · opérateur {ref}"
    return label


def _paid_with(order: Order) -> list[dict]:
    from apps.paiements import services as payments
    from apps.paiements.models import Payment

    rows = [
        {
            "label": _payment_label(p),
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
            "method": order.get_delivery_method_display()
            + (f" · {order.delivery_zone_name}" if order.delivery_zone_name else ""),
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


def _document(c: dict, title: str, right_lines: list[str]):
    """PDF commencé : pied de page légal, en-tête vendeur / document, blocs client et remise."""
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

    # En-tête : vendeur à gauche, document à droite.
    top = pdf.get_y()
    pdf.set_font(FONT, "B", 16)
    pdf.set_text_color(194, 78, 0)
    pdf.cell(width / 2, 8, _safe(seller.get("name", "")))
    pdf.set_text_color(20, 20, 20)
    pdf.cell(width / 2, 8, title, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    seller_lines = [seller.get("address", ""), seller.get("phone", ""), seller.get("email", "")]
    right_lines = (right_lines + ["", "", ""])[:3]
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
    return pdf, width


def render_pdf(invoice: Invoice) -> bytes:
    c = invoice.content
    pdf, width = _document(
        c,
        "FACTURE",
        [
            f"N° {c['number']}",
            f"Date : {c['issued_at']}",
            f"Commande {c['order']['number']} du {c['order']['date']}",
        ],
    )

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


@transaction.atomic
def issue_credit_note(order: Order, *, amount: int, mode: str, reason: str) -> CreditNote | None:
    """Émet la facture d'avoir d'un remboursement exécuté (aucune si la commande n'a pas de facture)."""
    invoice = Invoice.objects.filter(order=order).first()
    if invoice is None or amount <= 0:
        return None
    now = timezone.now()
    counter, _ = CreditNoteCounter.objects.select_for_update().get_or_create(year=now.year)
    counter.last += 1
    counter.save(update_fields=["last"])
    number = f"AV-{now.year}-{counter.last:06d}"
    already = sum(invoice.credit_notes.values_list("amount_xof", flat=True))
    content = {
        "number": number,
        "issued_at": timezone.localtime(now).strftime("%d/%m/%Y"),
        "invoice": {"number": invoice.number, "date": invoice.content.get("issued_at", "")},
        "order": invoice.content.get("order", {}),
        "seller": _seller(),
        "client": invoice.content.get("client", {}),
        "delivery": invoice.content.get("delivery", {}),
        "invoice_total": invoice.total_xof,
        "amount": amount,
        "refunded_total": already + amount,
        "mode": str(CreditNote.Mode(mode).label),
        "reason": reason[:255],
    }
    return CreditNote.objects.create(
        number=number,
        invoice=invoice,
        issued_at=now,
        amount_xof=amount,
        mode=mode,
        reason=reason[:255],
        content=content,
    )


def render_credit_note_pdf(note: CreditNote) -> bytes:
    c = note.content
    pdf, width = _document(
        c,
        "FACTURE D'AVOIR",
        [
            f"N° {c['number']}",
            f"Date : {c['issued_at']}",
            f"Corrige la facture {c['invoice']['number']} du {c['invoice']['date']}",
        ],
    )
    pdf.set_font(FONT, "", 9)
    pdf.multi_cell(0, 5, _safe(f"Commande {c['order'].get('number', '')} · motif : {c['reason']}"))
    pdf.ln(3)
    label_w, amount_w = width * 0.75, width * 0.25
    rows = [
        ("Montant de la facture d'origine", c["invoice_total"]),
        ("Remboursé par le présent avoir", c["amount"]),
        ("Total remboursé sur cette facture", c["refunded_total"]),
    ]
    for index, (label, amount) in enumerate(rows):
        pdf.set_font(FONT, "B" if index == 1 else "", 11 if index == 1 else 9)
        pdf.cell(label_w, 7, label, align="R")
        pdf.cell(amount_w, 7, fcfa(amount), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_font(FONT, "", 9)
    pdf.cell(0, 5, _safe(f"Mode de remboursement : {c['mode']}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 8.5)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(
        0,
        4.5,
        "Montants en francs CFA (XOF), toutes taxes comprises. La facture d'origine reste valable ; "
        "le présent avoir en diminue le montant à hauteur du remboursement.",
    )
    return bytes(pdf.output())


def _download(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


def credit_note_response(note):
    """Réponse HTTP qui fait télécharger la facture d'avoir au format PDF."""
    return _download(render_credit_note_pdf(note), f"avoir-{note.number}.pdf")


def pdf_response(invoice):
    """Réponse HTTP qui fait télécharger la facture au format PDF."""
    return _download(render_pdf(invoice), f"facture-{invoice.number}.pdf")
