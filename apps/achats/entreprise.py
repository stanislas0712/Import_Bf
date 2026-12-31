"""Espace entreprise : missions d'achat et lots de vente (cahier v2, § 6 et § 8).

Droits (domaine « missions ») : voir `purchase_missions.view_purchasemission` ; proposer,
ajuster, envoyer, annuler, clore `add_` / `change_purchasemission` ; accepter un prix au-delà
de la tolérance `peut_valider_prix` (validation, RG-MIS-02) ; lots `orders.*_salesbatch`.
Chaque refus est vérifié côté serveur.
"""

from datetime import datetime, time

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.backoffice.models import ExchangeRate
from apps.commandes.models import SalesBatch
from apps.comptes.acces import company_required

from . import services
from .models import MissionLine, PurchaseMission, PurchaseProof, StockoutCase

S = PurchaseMission.Status
PAGE_SIZE = 30
VIEW = "purchase_missions.view_purchasemission"
CHANGE = "purchase_missions.change_purchasemission"


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


class BatchForm(forms.Form):
    name = forms.CharField(label="Nom du lot", max_length=80)
    closes_on = forms.DateField(label="Clôture le", widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")


@company_required(VIEW)
def missions(request):
    status = request.GET.get("statut", "")
    queryset = PurchaseMission.objects.select_related("supplier", "batch").prefetch_related("lines")
    if status in S.values:
        queryset = queryset.filter(status=status)
    elif status == "en_retard":
        queryset = services.overdue_missions()
    else:
        status = ""
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    to_buy = services.items_to_buy()
    return render(
        request,
        "entreprise/missions.html",
        {
            "page": page,
            "status": status,
            "statuses": S.choices,
            "to_buy": to_buy,
            "to_buy_pieces": sum(item.quantity - services.allocated(item) for item in to_buy),
            "batch": SalesBatch.current(),
            "closed_batches": SalesBatch.objects.filter(status=SalesBatch.Status.CLOSED)[:10],
            "batch_form": BatchForm(),
            "open_stockouts": StockoutCase.objects.filter(status=StockoutCase.Status.OPEN).count(),
        },
    )


@require_POST
@company_required(VIEW)
def propose(request):
    _need(request, "purchase_missions.add_purchasemission")
    batch = None
    if request.POST.get("batch"):
        batch = get_object_or_404(SalesBatch, pk=request.POST["batch"])
    created, skipped = services.propose_missions(request.user, batch)
    if created:
        messages.success(
            request, f"{len(created)} mission(s) proposée(s) en brouillon : vérifiez-les, puis envoyez-les."
        )
    else:
        messages.info(request, "Rien à acheter : toutes les lignes payées sont déjà dans une mission.")
    if skipped:
        messages.warning(
            request,
            f"{len(skipped)} ligne(s) sans fournisseur actif laissée(s) de côté : "
            "rattachez la fiche à un fournisseur, puis proposez de nouveau.",
        )
    return redirect("company:missions")


@require_POST
@company_required(VIEW)
def batch_action(request):
    action = request.POST.get("action")
    try:
        if action == "ouvrir":
            _need(request, "orders.add_salesbatch")
            form = BatchForm(request.POST)
            if not form.is_valid():
                messages.error(request, "Indiquez le nom et la date de clôture du lot.")
                return redirect("company:missions")
            closes_at = timezone.make_aware(datetime.combine(form.cleaned_data["closes_on"], time(23, 59)))
            batch = services.open_batch(form.cleaned_data["name"], closes_at, request.user)
            messages.success(
                request, f"Lot « {batch} » ouvert jusqu’au {form.cleaned_data['closes_on']:%d/%m/%Y}."
            )
        elif action == "clore":
            _need(request, "orders.change_salesbatch")
            batch = get_object_or_404(SalesBatch, pk=request.POST.get("batch"))
            services.close_batch(batch, request.user)
            messages.success(request, f"Lot « {batch} » clôturé : proposez maintenant ses missions.")
        else:
            raise Http404
    except services.MissionError as exc:
        messages.error(request, str(exc))
    return redirect("company:missions")


@company_required(VIEW)
def mission_detail(request, pk):
    mission = get_object_or_404(
        PurchaseMission.objects.select_related("supplier", "batch", "created_by"), pk=pk
    )
    lines = list(
        mission.lines.select_related("product", "variant").prefetch_related("allocations__order_item__order")
    )
    rate = ExchangeRate.current()
    for line in lines:
        line.gap = services.price_gap(line, rate)
        line.price_ok = services.line_price_ok(line)
    proofs = services.named_proofs(mission)
    return render(
        request,
        "entreprise/mission.html",
        {
            "mission": mission,
            "lines": lines,
            "to_review": [line for line in lines if line.price_review == MissionLine.PriceReview.PENDING],
            "proofs": proofs,
            "invoices": [p for p in proofs if p.kind == PurchaseProof.Kind.INVOICE],
            "media": [p for p in proofs if p.kind != PurchaseProof.Kind.INVOICE],
            "check": services.purchase_checklist(mission, lines),
            "frieze": services.frieze(mission),
            "history": services.history(mission, proofs),
            "stockouts": StockoutCase.objects.filter(mission_line__mission=mission).select_related(
                "order_item__order"
            ),
            "tolerance": services.tolerance(),
        },
    )


@require_POST
@company_required(VIEW)
def mission_action(request, pk):
    _need(request, CHANGE)
    mission = get_object_or_404(PurchaseMission, pk=pk)
    action = request.POST.get("action")
    try:
        if action == "brouillon":
            deadline = forms.DateField(required=False).clean(request.POST.get("deadline") or None)
            services.update_draft(
                mission, request.user, instructions=request.POST.get("instructions", ""), deadline=deadline
            )
            messages.success(request, "Mission enregistrée.")
        elif action == "envoyer":
            services.send_mission(mission, request.user)
            messages.success(request, f"Mission {mission.number} envoyée au fournisseur.")
        elif action == "annuler":
            services.cancel_mission(mission, request.user, request.POST.get("reason", ""))
            messages.info(
                request, f"Mission {mission.number} annulée ; ses quantités reviennent dans « à acheter »."
            )
        elif action == "clore":
            services.close_mission(mission, request.user)
            messages.success(request, f"Mission {mission.number} clôturée.")
        else:
            raise Http404
    except (services.MissionError, forms.ValidationError) as exc:
        messages.error(request, exc.messages[0] if isinstance(exc, forms.ValidationError) else str(exc))
    return redirect("company:mission", pk=mission.pk)


@require_POST
@company_required(VIEW)
def line_action(request, pk, line_id):
    line = get_object_or_404(MissionLine, pk=line_id, mission_id=pk)
    action = request.POST.get("action")
    try:
        if action in ("valider_prix", "refuser_prix"):
            _need(request, "purchase_missions.peut_valider_prix")
            services.review_price(
                line, request.user, approve=action == "valider_prix", note=request.POST.get("note", "")
            )
            messages.success(request, "Décision enregistrée ; le fournisseur la voit sur sa mission.")
        elif action in ("modifier", "retirer"):
            _need(request, CHANGE)
            if action == "retirer":
                services.remove_line(line, request.user)
                messages.info(request, "Ligne retirée : ses quantités reviennent dans « à acheter ».")
            else:
                quantity = forms.IntegerField(min_value=1).clean(request.POST.get("quantity"))
                price = forms.DecimalField(min_value=0, decimal_places=2).clean(
                    request.POST.get("reference_price_cny")
                )
                services.update_line(line, request.user, quantity=quantity, reference_price_cny=price)
                messages.success(request, "Ligne mise à jour.")
        else:
            raise Http404
    except services.MissionError as exc:
        messages.error(request, str(exc))
    except forms.ValidationError as exc:
        messages.error(request, f"Quantité ou prix invalide : {exc.messages[0]}")
    return redirect("company:mission", pk=pk)


def serve_file(field_file):
    """Documents privés (preuves, photos de colis, douane) : servis par une vue qui a vérifié les droits."""
    name = field_file.name.rsplit("/", 1)[-1]
    return FileResponse(field_file.open("rb"), as_attachment=False, filename=name)


def serve_proof(proof):
    return serve_file(proof.file)


@company_required("purchase_missions.view_purchaseproof")
def proof(request, pk, proof_id):
    return serve_proof(get_object_or_404(PurchaseProof, pk=proof_id, mission_id=pk))
