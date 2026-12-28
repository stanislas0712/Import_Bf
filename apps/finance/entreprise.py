"""Espace entreprise : dépenses réelles, répartition, clôture et marges (lot 7).

Droits (domaine « finance », matrice « Dépenses et rapports ») : voir `finance.view_expense` ;
saisir et répartir `add_` / `change_expense` ; supprimer `delete_expense` ; clôturer un lot
`finance.peut_cloturer` (validation). Chaque refus est vérifié côté serveur ; le fournisseur
n'a jamais accès à ces écrans (404, `company_required`).
"""

import csv
from collections import defaultdict

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.achats.entreprise import serve_file
from apps.achats.models import PurchaseMission
from apps.commandes.models import Order, OrderItem
from apps.comptes.acces import company_required
from apps.expeditions.models import Shipment

from . import services
from .models import Expense

VIEW = "finance.view_expense"
PAGE_SIZE = 30
LOTS = {"mission": PurchaseMission, "expedition": Shipment}


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


def _lot(kind, pk):
    model = LOTS.get(kind)
    if model is None:
        raise Http404
    return get_object_or_404(model, pk=pk)


def _lot_kind(lot):
    return "mission" if isinstance(lot, PurchaseMission) else "expedition"


@company_required(VIEW)
def expenses(request):
    """Lots à suivre et dernières dépenses."""
    queryset = Expense.objects.select_related("mission", "shipment", "created_by")
    kind = request.GET.get("nature", "")
    if kind in Expense.Kind.values:
        queryset = queryset.filter(kind=kind)
    else:
        kind = ""
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    missions = (
        PurchaseMission.objects.filter(status__in=services.BOUGHT)
        .annotate(n=Count("expenses"), total=Sum("expenses__amount_xof"))
        .select_related("closure", "supplier")
        .order_by("-purchased_at", "-pk")[:20]
    )
    shipments = (
        Shipment.objects.exclude(status=Shipment.Status.BUILDING)
        .annotate(n=Count("expenses"), total=Sum("expenses__amount_xof"))
        .select_related("closure")
        .order_by("-pk")[:20]
    )
    return render(
        request,
        "entreprise/depenses.html",
        {
            "page": page,
            "kind": kind,
            "kinds": Expense.Kind.choices,
            "missions": missions,
            "shipments": shipments,
            "to_allocate": Expense.objects.filter(allocated_at__isnull=True).count(),
        },
    )


class ExpenseForm(forms.Form):
    kind = forms.ChoiceField(label="Nature")
    label = forms.CharField(label="Libellé", max_length=200)
    amount_xof = forms.CharField(label="Montant (FCFA)", max_length=20)
    paid_on = forms.DateField(label="Payée le", widget=forms.DateInput(attrs={"type": "date"}))
    key = forms.ChoiceField(label="Clé de répartition", choices=Expense.Key.choices)
    proof = forms.FileField(label="Justificatif (PDF ou photo, 10 Mo)")

    def __init__(self, *args, lot=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = [(k, Expense.Kind(k).label) for k in services.kinds_for(lot)]
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")
        self.fields["amount_xof"].widget.attrs.update(inputmode="numeric", placeholder="45000")
        self.fields["proof"].widget.attrs["accept"] = ".pdf,.jpg,.jpeg,.png,.webp"


def _manual(request):
    return {
        int(name.split("-", 1)[1]): value
        for name, value in request.POST.items()
        if name.startswith("part-") and name.split("-", 1)[1].isdigit() and value.strip()
    }


@company_required(VIEW)
def lot_detail(request, kind, pk):
    lot = _lot(kind, pk)
    form = ExpenseForm(lot=lot)
    if request.method == "POST":
        _need(request, "finance.add_expense")
        form = ExpenseForm(request.POST, request.FILES, lot=lot)
        if form.is_valid():
            data = form.cleaned_data
            try:
                expense = services.record_expense(
                    request.user,
                    lot=lot,
                    kind=data["kind"],
                    label=data["label"],
                    amount_xof=data["amount_xof"],
                    paid_on=data["paid_on"],
                    key=data["key"],
                    proof=data["proof"],
                    manual=_manual(request),
                )
            except services.FinanceError as exc:
                messages.error(request, str(exc))
            else:
                if expense.allocated_at:
                    messages.success(request, f"Dépense {expense.number} saisie et répartie.")
                else:
                    messages.info(
                        request,
                        f"Dépense {expense.number} saisie. Elle sera répartie quand le lot servira des "
                        "commandes (mission achetée ou expédition réceptionnée).",
                    )
                return redirect("company:finance_lot", kind=kind, pk=pk)
    report = services.lot_report(lot)
    shares = defaultdict(dict)
    for expense in report["expenses"]:
        for share in expense.allocations.all():
            shares[share.order_item_id][expense.pk] = share.amount_xof
    lines = [
        {
            "item": item,
            "quantity": quantity,
            "shares": [shares[item.pk].get(e.pk) for e in report["expenses"]],
            "total": sum(shares[item.pk].values()),
        }
        for item, quantity in sorted(report["served"].items(), key=lambda pair: pair[0].pk)
    ]
    return render(
        request,
        "entreprise/depense_lot.html",
        {
            "lot": lot,
            "lot_kind": kind,
            "report": report,
            "lines": lines,
            "form": form,
            "keys": Expense.Key.choices,
            "today": timezone.localdate(),
        },
    )


@require_POST
@company_required(VIEW)
def expense_action(request, pk):
    expense = get_object_or_404(Expense.objects.select_related("mission", "shipment"), pk=pk)
    lot = expense.lot
    action = request.POST.get("action")
    try:
        if action == "repartir":
            _need(request, "finance.change_expense")
            services.allocate(
                expense, request.user, manual=_manual(request), key=request.POST.get("key") or None
            )
            messages.success(request, f"Dépense {expense.number} répartie, au franc près.")
        elif action == "supprimer":
            _need(request, "finance.delete_expense")
            services.delete_expense(expense, request.user, request.POST.get("reason", ""))
            messages.info(request, f"Dépense {expense.number} supprimée.")
        else:
            raise Http404
    except services.FinanceError as exc:
        messages.error(request, str(exc))
    return redirect("company:finance_lot", kind=_lot_kind(lot), pk=lot.pk)


@require_POST
@company_required(VIEW)
def lot_close(request, kind, pk):
    _need(request, "finance.peut_cloturer")
    lot = _lot(kind, pk)
    try:
        services.close_lot(lot, request.user)
        messages.success(request, "Lot clôturé : ses dépenses et sa marge réelle sont figées.")
    except services.FinanceError as exc:
        messages.error(request, str(exc))
    return redirect("company:finance_lot", kind=kind, pk=pk)


@company_required(VIEW)
def expense_proof(request, pk):
    return serve_file(get_object_or_404(Expense, pk=pk).proof)


# --- Marges -------------------------------------------------------------------------------------

VIEWS = {"commandes": "Par commande", "produits": "Par produit", "lots": "Par lot"}
# Commandes payées : seules à porter un chiffre d'affaires et des coûts.
PAID = (
    Order.Status.PAID,
    Order.Status.PROCESSING,
    Order.Status.AWAITING_DELIVERY,
    Order.Status.DELIVERED,
    Order.Status.COMPLETED,
    Order.Status.DISPUTED,
)


def _paid_items():
    return OrderItem.objects.filter(order__status__in=PAID).select_related("order", "product", "variant")


def _by_order(results):
    groups = defaultdict(list)
    for r in results:
        groups[r["item"].order].append(r)
    rows = []
    for order, items in sorted(groups.items(), key=lambda pair: -pair[0].pk):
        rows.append(
            {
                "label": order.number,
                "order": order,
                **services.summarize(items),
                "final": all(services.is_final(r["item"]) for r in items),
            }
        )
    return rows


def _by_product(results):
    groups = defaultdict(list)
    for r in results:
        groups[r["item"].product].append(r)
    rows = []
    for product, items in groups.items():
        rows.append(
            {
                "label": product.name,
                "product": product,
                "quantity": sum(r["item"].quantity for r in items),
                **services.summarize(items),
            }
        )
    return sorted(rows, key=lambda row: row["margin_real"])


def _by_lot():
    rows = []
    lots = [
        *PurchaseMission.objects.filter(expenses__isnull=False).distinct().order_by("-pk")[:50],
        *Shipment.objects.filter(expenses__isnull=False).distinct().order_by("-pk")[:50],
    ]
    for lot in lots:
        report = services.lot_report(lot)
        rows.append(
            {
                "label": lot.number,
                "lot": lot,
                "lot_kind": _lot_kind(lot),
                "type": "Mission" if isinstance(lot, PurchaseMission) else "Expédition",
                "forecast": report["forecast"],
                "real": report["real"],
                "gap": report["gap"],
                "margin_forecast": report["margin_forecast"],
                "margin_real": report["margin_real"],
                "closed": report["closure"] is not None,
                "pending": len(report["to_allocate"]),
            }
        )
    return rows


@company_required(VIEW)
def margins(request):
    view = request.GET.get("vue", "commandes")
    if view not in VIEWS:
        view = "commandes"
    q = request.GET.get("q", "").strip()[:60]
    if view == "lots":
        rows = _by_lot()
        totals = None
    else:
        items = _paid_items()
        if q:
            items = items.filter(Q(order__number__icontains=q) | Q(product_name__icontains=q))
        results = services.item_results(items)
        rows = _by_order(results) if view == "commandes" else _by_product(results)
        totals = services.summarize(results)
    if request.GET.get("format") == "csv":
        return _csv(view, rows)
    return render(
        request,
        "entreprise/marges.html",
        {"view": view, "views": VIEWS, "rows": rows, "totals": totals, "q": q},
    )


def _csv(view, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="marges-{view}-{timezone.localdate():%Y%m%d}.csv"'
    )
    response.write("﻿")  # Excel ouvre l'UTF-8 correctement
    writer = csv.writer(response, delimiter=";")
    if view == "lots":
        writer.writerow(
            ["Lot", "Type", "Coût prévu", "Dépenses", "Écart", "Marge prévue", "Marge réelle", "Clôturé"]
        )
        for r in rows:
            writer.writerow(
                [
                    _cell(r["label"]),
                    r["type"],
                    r["forecast"],
                    r["real"],
                    r["gap"],
                    r["margin_forecast"],
                    r["margin_real"],
                    "oui" if r["closed"] else "non",
                ]
            )
        return response
    head = ["Commande"] if view == "commandes" else ["Produit", "Quantité"]
    writer.writerow(
        [*head, "Chiffre d'affaires", "Coût prévu", "Coût réel", "Écart", "Marge prévue", "Marge réelle"]
    )
    for r in rows:
        first = [_cell(r["label"])] if view == "commandes" else [_cell(r["label"]), r["quantity"]]
        writer.writerow(
            [
                *first,
                r["revenue"],
                r["cost_forecast"],
                r["cost_real"],
                r["gap"],
                r["margin_forecast"],
                r["margin_real"],
            ]
        )
    return response


def _cell(value):
    """Neutralise les formules à l'ouverture dans un tableur (=, +, -, @ en tête)."""
    text = str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
