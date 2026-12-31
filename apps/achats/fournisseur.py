"""Espace fournisseur : missions reçues, achats et preuves (cahier v2, § 6 et § 8).

Le fournisseur ne voit que ses missions, une fois envoyées, et aucune donnée client :
ni nom, ni téléphone, ni prix de vente (RG-ACC-02, RG-MIS-01). Une mission d'un autre
fournisseur, ou encore en brouillon, donne 404.
"""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.comptes.acces import supplier_required

from . import services
from .entreprise import serve_proof
from .models import MissionLine, PurchaseMission, PurchaseProof

S = PurchaseMission.Status


def _mine(request, pk):
    return get_object_or_404(PurchaseMission.objects.exclude(status=S.DRAFT), pk=pk, supplier=request.user)


@supplier_required
def missions(request):
    queryset = PurchaseMission.objects.filter(supplier=request.user).exclude(status=S.DRAFT)
    return render(
        request,
        "fournisseur/missions.html",
        {
            "to_do": queryset.filter(status__in=[S.SENT, S.ACCEPTED, S.PURCHASED, S.PREPARING]),
            "done": queryset.exclude(status__in=[S.SENT, S.ACCEPTED, S.PURCHASED, S.PREPARING])[:30],
        },
    )


@supplier_required
def mission_detail(request, pk):
    mission = _mine(request, pk)
    lines = list(mission.lines.select_related("product").prefetch_related("product__images"))
    tolerance = services.tolerance()
    for line in lines:
        line.price_ok = services.line_price_ok(line)
        line.ceiling = line.reference_price_cny * (1 + tolerance)
    proofs = services.named_proofs(mission)
    return render(
        request,
        "fournisseur/mission.html",
        {
            "mission": mission,
            "lines": lines,
            "proofs": proofs,
            "invoices": [p for p in proofs if p.kind == PurchaseProof.Kind.INVOICE],
            "media": [p for p in proofs if p.kind != PurchaseProof.Kind.INVOICE],
            "proof_kinds": PurchaseProof.Kind.choices,
            "tolerance": tolerance,
            "check": services.purchase_checklist(mission, lines),
            "frieze": services.frieze(mission),
        },
    )


def _decimal(value):
    try:
        return Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, AttributeError):
        return None


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@require_POST
@supplier_required
def mission_action(request, pk):
    mission = _mine(request, pk)
    action = request.POST.get("action")
    try:
        if action == "accepter":
            services.accept_mission(mission, request.user)
            messages.success(
                request, _("Mission acceptée. Annoncez le prix réel de chaque article avant d’acheter.")
            )
        elif action == "refuser":
            services.refuse_mission(mission, request.user, request.POST.get("reason", ""))
            messages.info(request, _("Mission refusée. L’entreprise est prévenue."))
        elif action == "prix":
            line = get_object_or_404(MissionLine, pk=request.POST.get("line"), mission=mission)
            line = services.report_price(
                line, request.user, _decimal(request.POST.get("real_price_cny")), request.POST.get("note", "")
            )
            if line.price_review == MissionLine.PriceReview.PENDING:
                messages.warning(
                    request,
                    _("Prix au-delà de la tolérance : attendez l’accord de l’entreprise avant d’acheter."),
                )
            else:
                messages.success(request, _("Prix enregistré."))
        elif action == "preuve":
            upload = request.FILES.get("file")
            if upload is None:
                messages.error(request, _("Choisissez le fichier à envoyer."))
            else:
                services.add_proof(mission, request.user, request.POST.get("kind", ""), upload)
                messages.success(request, _("Preuve ajoutée."))
        elif action == "achat":
            quantities = {line.pk: _int(request.POST.get(f"qty-{line.pk}")) for line in mission.lines.all()}
            services.confirm_purchase(mission, request.user, quantities)
            messages.success(request, _("Achat confirmé. Merci !"))
        elif action == "preparation":
            services.mark_preparing(mission, request.user)
            messages.success(request, _("Mission en préparation."))
        elif action == "remise":
            services.hand_over(mission, request.user, request.POST.get("note", ""))
            messages.success(request, _("Remise au transporteur enregistrée."))
        else:
            raise Http404
    except services.MissionError as exc:
        messages.error(request, str(exc))
    return redirect("supplier:mission", pk=mission.pk)


@supplier_required
def proof(request, pk, proof_id):
    mission = _mine(request, pk)
    return serve_proof(get_object_or_404(PurchaseProof, pk=proof_id, mission=mission))
