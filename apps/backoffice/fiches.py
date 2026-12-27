"""Espace entreprise : propositions des fournisseurs et fiches produits (cahier v2, § 4 et § 8).

Droits (apps/comptes/groupes.py) :
- voir les propositions et les fiches : `sourcing.view_productproposal`, `catalog.view_product` ;
- décider d'une proposition : `sourcing.change_productproposal` (+ `catalog.add_product` pour
  créer la fiche) ;
- modifier une fiche, changer son statut, demander une confirmation : `catalog.change_product`
  (RG-CAT-01 : seule l'entreprise publie, modifie, suspend ou retire) ;
- voir les prix et leur historique : `catalog.view_pricehistory` ; adopter un nouveau prix
  d'achat annoncé par le fournisseur : `catalog.add_pricehistory` (domaine « prix » en écriture).
"""

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.forms import modelformset_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.catalogue import disponibilite
from apps.catalogue.models import Category, Product, ProductVariant
from apps.catalogue.services import ALLOWED_TRANSITIONS, REASON_REQUIRED, TransitionError, change_status
from apps.comptes.acces import company_required
from apps.sourcing import services as sourcing
from apps.sourcing.models import AvailabilityConfirmation, ProductProposal

P = ProductProposal.Status
S = Product.Status
PR = AvailabilityConfirmation.PriceReview
PAGE_SIZE = 30
TO_REVIEW = (P.PROPOSED, P.IN_REVIEW)

ACTION_LABELS = {
    S.IN_REVIEW: "Remettre en révision",
    S.PRICED: "Calculer le prix",
    S.PUBLISHED: "Publier",
    S.SUSPENDED: "Suspendre",
    S.WITHDRAWN: "Retirer du catalogue",
    S.PROPOSED: "Renvoyer à l'auteur",
    S.REJECTED: "Refuser",
}


class ProductEditForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ["name", "description", "category", "hs_code"]
        labels = {
            "name": "Nom en français",
            "description": "Description en français",
            "category": "Catégorie",
            "hs_code": "Code SH",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(is_active=True).order_by("name")
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "field")


VariantFormSet = modelformset_factory(
    ProductVariant,
    fields=["label", "is_active"],
    labels={"label": "Libellé en français", "is_active": "En vente"},
    extra=0,
)


# --- Propositions --------------------------------------------------------------------------------


@company_required("sourcing.view_productproposal")
def proposals(request):
    status = request.GET.get("statut", "a_examiner")
    queryset = ProductProposal.objects.select_related("supplier").prefetch_related("photos")
    if status == "a_examiner":
        queryset = queryset.filter(status__in=TO_REVIEW).order_by("updated_at")
    elif status in P.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    q = request.GET.get("q", "").strip()
    if q:
        queryset = queryset.filter(
            Q(name__icontains=q) | Q(supplier__email__icontains=q) | Q(supplier__last_name__icontains=q)
        )
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/propositions.html",
        {"page": page, "status": status, "statuses": P.choices, "q": q},
    )


@company_required("sourcing.view_productproposal")
def proposal_detail(request, pk):
    proposal = get_object_or_404(ProductProposal.objects.select_related("supplier", "product"), pk=pk)
    if request.method == "POST":
        if not request.user.has_perm("sourcing.change_productproposal"):
            raise PermissionDenied
        action, note = request.POST.get("action"), request.POST.get("note", "")
        try:
            if action == "examiner":
                sourcing.start_review(proposal, request.user)
                messages.success(
                    request, "Proposition prise en charge : le fournisseur ne peut plus la modifier."
                )
            elif action == "accepter":
                if not request.user.has_perm("catalog.add_product"):
                    raise PermissionDenied
                product = sourcing.accept_proposal(proposal, request.user)
                messages.success(request, "Fiche créée. Traduisez-la, choisissez la catégorie et le code SH.")
                return redirect("company:product", pk=product.pk)
            elif action == "complement":
                sourcing.request_info(proposal, request.user, note)
                messages.success(request, "Complément demandé au fournisseur.")
            elif action == "refuser":
                sourcing.reject(proposal, request.user, note)
                messages.success(request, "Proposition refusée ; le fournisseur voit le motif.")
            else:
                raise Http404
        except sourcing.SourcingError as exc:
            messages.error(request, str(exc))
        return redirect("company:proposal", pk=pk)
    return render(
        request,
        "entreprise/proposition.html",
        {
            "proposal": proposal,
            "events": proposal.events.select_related("by")[:30],
            "decidable": proposal.status in TO_REVIEW,
        },
    )


# --- Fiches --------------------------------------------------------------------------------------


@company_required("catalog.view_product")
def products(request):
    status = request.GET.get("statut", "")
    queryset = Product.objects.select_related("category", "supplier").prefetch_related("images")
    if status == "alertes":
        queryset = queryset.filter(confirmations__price_review=PR.PENDING).distinct()
    elif status == "ruptures":
        queryset = queryset.filter(Q(variants__out_of_stock=True) | Q(status=S.SUSPENDED)).distinct()
    elif status in S.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    q = request.GET.get("q", "").strip()
    if q:
        queryset = queryset.filter(
            Q(name__icontains=q) | Q(name_original__icontains=q) | Q(reference__iexact=q)
        )
    page = Paginator(queryset.order_by("-updated_at"), PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/fiches.html",
        {"page": page, "status": status, "statuses": S.choices, "q": q},
    )


def _transitions(product):
    allowed = ALLOWED_TRANSITIONS.get(S(product.status), set())
    return [
        {"value": to, "label": ACTION_LABELS[to], "reason": (S(product.status), to) in REASON_REQUIRED}
        for to in (S.PRICED, S.PUBLISHED, S.SUSPENDED, S.WITHDRAWN, S.IN_REVIEW, S.PROPOSED, S.REJECTED)
        if to in allowed
    ]


@company_required("catalog.view_product")
def product_detail(request, pk):
    product = get_object_or_404(Product.objects.select_related("category", "supplier"), pk=pk)
    can_edit = request.user.has_perm("catalog.change_product")
    form = ProductEditForm(instance=product)
    formset = VariantFormSet(queryset=product.variants.all(), prefix="v")
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied
        form = ProductEditForm(request.POST, instance=product)
        formset = VariantFormSet(request.POST, queryset=product.variants.all(), prefix="v")
        if form.is_valid() and formset.is_valid():
            form.save()
            formset.save()
            messages.success(request, "Fiche enregistrée.")
            return redirect("company:product", pk=pk)
    days = disponibilite.valid_days()
    variants = list(product.variants.all())
    for v in variants:
        v.recent = disponibilite.is_recent(v.confirmed_at, days=days)
    see_prices = request.user.has_perm("catalog.view_pricehistory")
    return render(
        request,
        "entreprise/fiche.html",
        {
            "product": product,
            "can_edit": can_edit,
            "form": form,
            "formset": formset,
            "transitions": _transitions(product) if can_edit else [],
            "variants": variants,
            "days": days,
            "product_recent": disponibilite.is_recent(product.confirmed_at, days=days),
            "supplier": sourcing.supplier_of(product),
            "pending": product.confirmations.filter(
                status=AvailabilityConfirmation.Status.PENDING
            ).select_related("variant"),
            "price_reviews": product.confirmations.filter(price_review=PR.PENDING).select_related(
                "variant", "supplier"
            )
            if see_prices
            else [],
            "can_accept_price": request.user.has_perm("catalog.add_pricehistory"),
            "see_prices": see_prices,
            "history": product.price_history.select_related("variant", "changed_by")[:30]
            if see_prices
            else [],
            "status_logs": product.status_logs.select_related("changed_by")[:15],
            "proposal": getattr(product, "proposal", None),
        },
    )


@company_required("catalog.change_product")
@require_POST
def product_status(request, pk):
    product = get_object_or_404(Product, pk=pk)
    to_status = request.POST.get("to_status", "")
    if to_status not in S.values:
        raise Http404
    try:
        change_status(product, to_status, by=request.user, note=request.POST.get("note", ""))
    except TransitionError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Fiche « {S(to_status).label} ».")
    return redirect("company:product", pk=pk)


@company_required("catalog.change_product")
@require_POST
def request_confirmation(request, pk):
    product = get_object_or_404(Product, pk=pk)
    variant = None
    if request.POST.get("variant"):
        if not request.POST["variant"].isdigit():
            raise Http404
        variant = get_object_or_404(ProductVariant, pk=request.POST["variant"], product=product)
    try:
        sourcing.request_confirmation(product, variant, request.user)
    except sourcing.SourcingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Confirmation demandée au fournisseur, prévenu par e-mail.")
    return redirect("company:product", pk=pk)


@company_required("catalog.add_pricehistory")
@require_POST
def supplier_price(request, pk, confirmation_id):
    confirmation = get_object_or_404(
        AvailabilityConfirmation, pk=confirmation_id, product_id=pk, price_review=PR.PENDING
    )
    try:
        if request.POST.get("action") == "accepter":
            sourcing.accept_supplier_price(confirmation, request.user)
            messages.success(request, "Nouveau prix d'achat adopté ; le prix de vente est recalculé.")
        else:
            sourcing.dismiss_supplier_price(confirmation, request.user, request.POST.get("note", ""))
            messages.success(request, "Nouveau prix écarté : la fiche garde son prix d'achat.")
    except sourcing.SourcingError as exc:
        messages.error(request, str(exc))
    return redirect("company:product", pk=pk)
