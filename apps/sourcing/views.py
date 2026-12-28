"""Espace fournisseur (/fournisseur/) : propositions de produits et disponibilité (cahier v2, § 4).

Le fournisseur ne voit que ses propositions et les fiches créées à partir d'elles, sans
client, sans prix de vente et sans marge (RG-ACC-02). Une fiche d'un autre fournisseur
renvoie une 404. Missions d'achat et colis arrivent aux lots 5 et 6.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.catalogue import disponibilite
from apps.catalogue.images import to_webp
from apps.catalogue.models import Product, ProductVariant
from apps.comptes.acces import supplier_required
from apps.gestionnaire.forms import ImportForm
from apps.gestionnaire.views import STATUS_LABELS

from . import excel, services
from .forms import MAX_PHOTOS, ConfirmationForm, ProposalForm, VariantFormSet
from .models import AvailabilityConfirmation, ProductProposal, ProposalPhoto

P = ProductProposal.Status
C = AvailabilityConfirmation.Status
PAGE_SIZE = 30


def _pending_confirmations(user):
    return (
        AvailabilityConfirmation.objects.filter(supplier=user, status=C.PENDING)
        .select_related("product", "variant")
        .order_by("requested_at")
    )


def _proposal_tiles(proposals, url=""):
    """Chiffres du fournisseur, calculés sur ses seules propositions."""
    counts = dict(proposals.order_by().values_list("status").annotate(n=Count("pk")))
    return [
        {
            "label": "En attente d'examen",
            "value": counts.get(P.PROPOSED, 0) + counts.get(P.IN_REVIEW, 0),
            "icon": "hourglass-half",
        },
        {
            "label": "Complément demandé",
            "value": counts.get(P.NEEDS_INFO, 0),
            "icon": "comment-dots",
            "url": f"{url}?statut={P.NEEDS_INFO}",
            "ton": "attention",
        },
        {
            "label": "Fiches créées",
            "value": counts.get(P.ACCEPTED, 0),
            "icon": "circle-check",
            "url": f"{url}?statut={P.ACCEPTED}",
        },
    ]


def _todo(user, pending, proposals):
    """« À faire » du fournisseur (refonte A1) : missions, colis, confirmations, compléments."""
    from django.utils import timezone

    from apps.achats import services as missions
    from apps.achats.models import PurchaseMission
    from apps.expeditions import services as shipments

    S = PurchaseMission.Status
    today = timezone.localdate()
    rows = []
    open_missions = (
        PurchaseMission.objects.filter(
            supplier=user, status__in=[S.SENT, S.ACCEPTED, S.PURCHASED, S.PREPARING]
        )
        .prefetch_related("lines")
        .order_by("deadline", "pk")
    )
    for mission in open_missions:
        url = reverse("supplier:mission", args=[mission.pk])
        late = mission.deadline and mission.deadline < today and mission.status in (S.SENT, S.ACCEPTED)
        if mission.status == S.SENT:
            n = len(mission.lines.all())
            row = {
                "task": f"Mission {mission.number} à accepter",
                "detail": f"{n} article{'s' if n > 1 else ''}",
                "state": "À accepter",
                "ton": "info",
                "action": "Ouvrir",
            }
        elif mission.status == S.ACCEPTED:
            check = missions.purchase_checklist(mission, list(mission.lines.all()))
            row = {
                "task": f"Mission {mission.number} à acheter",
                "detail": f"{check['prices_done']} prix sur {check['prices_total']}, "
                f"{check['proofs_done']} preuve{'s' if check['proofs_done'] > 1 else ''} sur 2",
                "state": "À acheter",
                "ton": "attention",
                "action": "Ouvrir",
            }
        else:
            row = {
                "task": f"Mission {mission.number} à remettre au transporteur",
                "detail": "",
                "state": mission.get_status_display(),
                "ton": "neutre",
                "action": "Ouvrir",
            }
        if late:
            row.update(state="En retard", ton="alerte")
        rows.append({**row, "deadline": mission.deadline, "url": url})
    to_pack = sum(quantity for _, quantity in shipments.lines_to_pack(user))
    if to_pack:
        rows.append(
            {
                "task": f"{to_pack} pièce{'s' if to_pack > 1 else ''} à mettre en colis",
                "detail": "Poids, dimensions et au moins une photo par colis",
                "state": "À emballer",
                "ton": "attention",
                "action": "Emballer",
                "url": reverse("supplier:parcels"),
            }
        )
    count = pending.count()
    if count:
        plural = "s" if count > 1 else ""
        rows.append(
            {
                "task": f"{count} confirmation{plural} de disponibilité demandée{plural}",
                "detail": "",
                "state": "À confirmer",
                "ton": "info",
                "action": "Répondre",
                "url": reverse("supplier:confirmations"),
            }
        )
    for proposal in proposals.filter(status=P.NEEDS_INFO).order_by("-updated_at")[:10]:
        rows.append(
            {
                "task": f"Proposition « {proposal.name} » à compléter",
                "detail": f"« {proposal.review_note} »" if proposal.review_note else "",
                "state": "Complément demandé",
                "ton": "info",
                "action": "Compléter",
                "url": reverse("supplier:proposal", args=[proposal.pk]),
            }
        )
    return rows


@supplier_required
def home(request):
    proposals = ProductProposal.objects.filter(supplier=request.user)
    pending = _pending_confirmations(request.user)
    counts = dict(proposals.order_by().values_list("status").annotate(n=Count("pk")))
    return render(
        request,
        "fournisseur/accueil.html",
        {
            "todo": _todo(request.user, pending, proposals),
            "stats": [
                (sum(counts.values()), "produits proposés", "produit proposé"),
                (
                    counts.get(P.PROPOSED, 0) + counts.get(P.IN_REVIEW, 0),
                    "en attente d’examen",
                    "en attente d’examen",
                ),
                (counts.get(P.ACCEPTED, 0), "fiches créées", "fiche créée"),
            ],
        },
    )


@supplier_required
def proposals(request):
    status = request.GET.get("statut", "")
    mine = ProductProposal.objects.filter(supplier=request.user)
    queryset = mine.prefetch_related("photos")
    if status in P.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    q = request.GET.get("q", "").strip()[:100]
    if q:
        queryset = queryset.filter(name__icontains=q)
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    total = {"label": "Produits proposés", "value": mine.count(), "icon": "boxes-stacked", "url": "?"}
    return render(
        request,
        "fournisseur/propositions.html",
        {
            "page": page,
            "status": status,
            "statuses": P.choices,
            "q": q,
            "tuiles": [total, *_proposal_tiles(mine)],
        },
    )


def _own_proposal(request, pk):
    return get_object_or_404(ProductProposal, pk=pk, supplier=request.user)


def _photos(request, proposal, errors):
    files = request.FILES.getlist("photos")
    existing = proposal.photos.count() if proposal.pk else 0
    if existing + len(files) > MAX_PHOTOS:
        errors.append(f"{MAX_PHOTOS} photos au maximum : supprimez-en avant d'en ajouter.")
        return []
    converted = []
    for f in files:
        try:
            converted.append(to_webp(f))
        except ValidationError as exc:
            errors.extend(exc.messages)
    return converted


@supplier_required
def proposal_form(request, pk=None):
    proposal = _own_proposal(request, pk) if pk else ProductProposal(supplier=request.user)
    if pk and not proposal.editable:
        messages.info(
            request, "Cette proposition est en cours d'examen ou déjà acceptée : elle ne se modifie plus."
        )
        return redirect("supplier:proposal", pk=pk)
    form = ProposalForm(request.POST or None, instance=proposal)
    formset = VariantFormSet(request.POST or None, instance=proposal, prefix="v")
    errors = []
    if request.method == "POST":
        photos = _photos(request, proposal, errors)
        if not photos and not (proposal.pk and proposal.photos.exists()):
            errors.append("Ajoutez au moins une vraie photo du produit.")
        if form.is_valid() and formset.is_valid() and not errors:
            with transaction.atomic():
                created = proposal.pk is None
                proposal = form.save()
                formset.instance = proposal
                formset.save()
                start = proposal.photos.count()
                for i, content in enumerate(photos):
                    ProposalPhoto.objects.create(proposal=proposal, image=content, position=start + i)
                services.proposal_saved(proposal, request.user, created=created)
            messages.success(request, "Proposition envoyée à l'équipe pour examen.")
            return redirect("supplier:proposal", pk=proposal.pk)
    return render(
        request,
        "fournisseur/proposition_form.html",
        {"form": form, "formset": formset, "proposal": proposal, "errors": errors, "max_photos": MAX_PHOTOS},
    )


@supplier_required
def proposal_detail(request, pk):
    proposal = _own_proposal(request, pk)
    product = proposal.product
    context = {"proposal": proposal, "events": proposal.events.select_related("by")[:30]}
    if product is not None:
        context.update(_availability_context(product))
    return render(request, "fournisseur/proposition.html", context)


def _availability_context(product):
    """Ce que le fournisseur voit d'une fiche : statut, options, stock, prix d'achat, disponibilité.

    Jamais le prix de vente, le coût de revient ni la marge (RG-ACC-02).
    """
    days = disponibilite.valid_days()
    variants = list(product.variants.all())
    for v in variants:
        v.recent = disponibilite.is_recent(v.confirmed_at, days=days)
    return {
        "product": product,
        "product_label": STATUS_LABELS[Product.Status(product.status)],
        "product_recent": disponibilite.is_recent(product.confirmed_at, days=days),
        "variants": variants,
        "days": days,
        "form": ConfirmationForm(initial={"available": "1"}),
    }


@supplier_required
@require_POST
def delete_photo(request, pk, photo_id):
    proposal = _own_proposal(request, pk)
    if not proposal.editable:
        raise Http404
    get_object_or_404(ProposalPhoto, pk=photo_id, proposal=proposal).delete()
    messages.success(request, "Photo supprimée.")
    return redirect("supplier:edit", pk=pk)


@supplier_required
def import_excel(request):
    form = ImportForm(request.POST or None, request.FILES or None)
    errors = []
    if request.method == "POST" and form.is_valid():
        try:
            created = excel.import_proposals(form.cleaned_data["file"], request.user)
        except excel.ImportError_ as exc:
            errors = exc.errors
        else:
            messages.success(
                request, f"{len(created)} proposition(s) importée(s). Ajoutez maintenant leurs photos."
            )
            return redirect("supplier:proposals")
    return render(request, "fournisseur/import.html", {"form": form, "errors": errors})


@supplier_required
def excel_template(request):
    response = HttpResponse(
        excel.template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="modele-propositions.xlsx"'
    return response


@supplier_required
def confirmations(request):
    return render(
        request,
        "fournisseur/confirmations.html",
        {
            "confirmations": _pending_confirmations(request.user),
            "form": ConfirmationForm(initial={"available": "1"}),
        },
    )


@supplier_required
@require_POST
def confirm(request, pk):
    """Disponibilité d'une fiche (ou d'une de ses options) : demandée ou spontanée."""
    product = get_object_or_404(Product, pk=pk, supplier=request.user)
    variant = None
    if request.POST.get("variant"):
        if not request.POST["variant"].isdigit():
            raise Http404
        variant = get_object_or_404(ProductVariant, pk=request.POST["variant"], product=product)
    form = ConfirmationForm(request.POST)
    back = request.POST.get("back") == "confirmations"
    if not form.is_valid():
        for error in form.errors.values():
            messages.error(request, " ".join(error))
    else:
        data = form.cleaned_data
        try:
            services.confirm_availability(
                product,
                variant,
                request.user,
                available=data["available"],
                stock=data["stock"],
                price_cny=data["price_cny"],
                note=data["note"],
            )
        except services.SourcingError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                "Disponibilité confirmée, merci."
                if data["available"]
                else "Rupture enregistrée : la vente est arrêtée et l'équipe est prévenue.",
            )
    if back:
        return redirect("supplier:confirmations")
    if hasattr(product, "proposal"):
        return redirect("supplier:proposal", pk=product.proposal.pk)
    return redirect("supplier:home")
