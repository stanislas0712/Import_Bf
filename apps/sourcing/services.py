"""Circuit des propositions et de la disponibilité (cahier v2, § 4).

Proposée → En révision → Fiche créée
        ↘ Complément demandé / Refusée → (corrigée par le fournisseur) → Proposée

Les décisions de l'entreprise passent toutes par ce module : il tient l'historique visible
du fournisseur, le journal d'audit et les e-mails.
"""

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from apps.catalogue.models import Product, ProductImage, ProductStatusLog, ProductVariant
from apps.catalogue.pricing import PricingContext, PricingError
from apps.catalogue.services import (
    REPRICED_STATUSES,
    TransitionError,
    apply_price,
    change_status,
    record_price,
)
from apps.comptes.langue import speaking_to
from apps.journal import services as journal
from apps.notifications import services as notifications

from .models import AvailabilityConfirmation, ProductProposal, ProposalEvent

P = ProductProposal.Status
C = AvailabilityConfirmation.Status
PR = AvailabilityConfirmation.PriceReview
DECIDABLE = (P.PROPOSED, P.IN_REVIEW)
TEAM_PERMISSION = "sourcing.change_productproposal"


class SourcingError(Exception):
    pass


def _url(name, *args):
    return settings.SITE_URL.rstrip("/") + reverse(name, args=args)


def _event(proposal, from_status, to_status, by, note=""):
    ProposalEvent.objects.create(
        proposal=proposal, from_status=from_status, to_status=to_status, by=by, note=note[:500]
    )


def _set_status(proposal, to_status, by, note=""):
    from_status = proposal.status
    proposal.status = to_status
    proposal.save()
    _event(proposal, from_status, to_status, by, note)
    journal.record(
        journal.Action.PROPOSAL,
        actor=by,
        obj=proposal,
        changes={"status": [from_status, to_status]},
        note=note,
    )


def _tell_supplier(proposal, subject, intro, **values):
    """E-mail au fournisseur, dans sa langue (§ 10) : `subject` et `intro` sont des textes à traduire."""
    supplier = proposal.supplier
    with speaking_to(supplier):
        values = {"product": proposal.name, **values}
        notifications.email_user(
            supplier.email,
            f"{subject} – {settings.SITE_NAME}",
            gettext("Bonjour %(name)s,\n\n%(intro)s\n\nVoir la proposition : %(url)s\n\n%(site)s")
            % {
                "name": supplier.get_short_name(),
                "intro": str(intro) % values,
                "url": _url("supplier:proposal", proposal.pk),
                "site": settings.SITE_NAME,
            },
            user=supplier,
        )


# --- Fournisseur ---------------------------------------------------------------------------------


@transaction.atomic
def proposal_saved(proposal, by, *, created):
    """À appeler après l'enregistrement d'une proposition par le fournisseur.

    Une proposition renvoyée (complément demandé ou refus) et corrigée repart chez l'entreprise.
    """
    if created:
        _event(proposal, "", P.PROPOSED, by)
        journal.record(journal.Action.PROPOSAL, actor=by, obj=proposal, changes={"status": ["", P.PROPOSED]})
    elif proposal.status in (P.NEEDS_INFO, P.REJECTED):
        _set_status(proposal, P.PROPOSED, by, "Corrigée par le fournisseur")
    else:
        return
    notifications.email_team(
        f"Proposition à examiner : {proposal.name}",
        f"{proposal.supplier.get_short_name()} a envoyé une proposition.\n\n"
        f"{_url('company:proposal', proposal.pk)}",
        permission=TEAM_PERMISSION,
    )


# --- Entreprise ----------------------------------------------------------------------------------


def _lock(proposal):
    return ProductProposal.objects.select_for_update().get(pk=proposal.pk)


def _check_decidable(proposal):
    if proposal.status not in DECIDABLE:
        raise SourcingError(f"Cette proposition est déjà « {proposal.get_status_display()} ».")


@transaction.atomic
def start_review(proposal, by):
    proposal = _lock(proposal)
    if proposal.status != P.PROPOSED:
        raise SourcingError("Seule une proposition « Proposée » peut être prise en charge.")
    proposal.reviewed_by, proposal.reviewed_at = by, timezone.now()
    _set_status(proposal, P.IN_REVIEW, by)
    return proposal


@transaction.atomic
def request_info(proposal, by, note):
    note = (note or "").strip()
    if not note:
        raise SourcingError("Précisez le complément attendu : le fournisseur le lira.")
    proposal = _lock(proposal)
    _check_decidable(proposal)
    proposal.review_note, proposal.reviewed_by, proposal.reviewed_at = note, by, timezone.now()
    _set_status(proposal, P.NEEDS_INFO, by, note)
    _tell_supplier(
        proposal,
        gettext_lazy("Complément demandé"),
        gettext_lazy("Pour « %(product)s », il nous manque :\n%(note)s"),
        note=note,
    )
    return proposal


@transaction.atomic
def reject(proposal, by, note):
    note = (note or "").strip()
    if not note:
        raise SourcingError("Indiquez le motif du refus : le fournisseur le lira.")
    proposal = _lock(proposal)
    _check_decidable(proposal)
    proposal.review_note, proposal.reviewed_by, proposal.reviewed_at = note, by, timezone.now()
    _set_status(proposal, P.REJECTED, by, note)
    _tell_supplier(
        proposal,
        gettext_lazy("Proposition refusée"),
        gettext_lazy("« %(product)s » n'est pas retenue. Motif :\n%(note)s"),
        note=note,
    )
    return proposal


@transaction.atomic
def accept_proposal(proposal, by) -> Product:
    """Crée la fiche produit à partir de la proposition, sans ressaisie (cahier v2, § 4, étape 3).

    Tout est copié : textes, prix d'achat, poids, dimensions, quantité minimale, stock,
    options et photos. La fiche commence « En révision » : l'entreprise la traduit,
    la catégorise, choisit le code SH, puis fait calculer le prix.
    """
    proposal = _lock(proposal)
    _check_decidable(proposal)
    if not proposal.photos.exists():
        raise SourcingError("Aucune photo : demandez un complément au fournisseur avant de créer la fiche.")
    now = timezone.now()
    product = Product.objects.create(
        supplier=proposal.supplier,
        status=Product.Status.IN_REVIEW,
        name_original=proposal.name,
        description_original=proposal.description,
        name=proposal.name,
        description=proposal.description,
        price_cny=proposal.price_cny,
        weight_kg=proposal.weight_kg,
        length_cm=proposal.length_cm,
        width_cm=proposal.width_cm,
        height_cm=proposal.height_cm,
        min_order_qty=proposal.min_order_qty,
        stock=proposal.stock,
        reviewed_by=by,
        confirmed_at=proposal.updated_at,
    )
    note = f"Proposition de {proposal.supplier.get_short_name()}"
    record_price(product, price_cny=product.price_cny, source="proposal", by=proposal.supplier, note=note)
    for option in proposal.variants.all():
        variant = ProductVariant.objects.create(
            product=product,
            label_original=option.label,
            label=option.label,
            price_cny=option.price_cny,
            weight_kg=option.weight_kg,
            stock=option.stock,
            confirmed_at=proposal.updated_at,
        )
        if option.price_cny is not None:
            record_price(
                product,
                variant,
                price_cny=option.price_cny,
                source="proposal",
                by=proposal.supplier,
                note=note,
            )
    for position, photo in enumerate(proposal.photos.all()):
        photo.image.open("rb")
        try:
            content = ContentFile(photo.image.read(), name=photo.image.name.rsplit("/", 1)[-1])
        finally:
            photo.image.close()
        ProductImage.objects.create(product=product, image=content, position=position)
    ProductStatusLog.objects.create(
        product=product, to_status=product.status, changed_by=by, note="Fiche créée depuis la proposition"
    )
    proposal.product, proposal.review_note = product, ""
    proposal.reviewed_by, proposal.reviewed_at = by, now
    _set_status(proposal, P.ACCEPTED, by)
    _tell_supplier(
        proposal,
        gettext_lazy("Proposition acceptée"),
        gettext_lazy("« %(product)s » est acceptée : l'équipe prépare la fiche avant la mise en ligne."),
    )
    return product


# --- Disponibilité -------------------------------------------------------------------------------


def supplier_of(product):
    """Le fournisseur qui confirme la disponibilité de la fiche, ou None."""
    supplier = product.supplier
    return supplier if supplier.is_supplier and supplier.is_active else None


@transaction.atomic
def request_confirmation(product, variant, by):
    """L'entreprise demande au fournisseur de confirmer la disponibilité (RG-DEV-02)."""
    supplier = supplier_of(product)
    if supplier is None:
        raise SourcingError("Cette fiche n'a pas de fournisseur actif pour confirmer la disponibilité.")
    if variant is not None and variant.product_id != product.pk:
        raise SourcingError("Cette option n'appartient pas à la fiche.")
    pending = AvailabilityConfirmation.objects.filter(
        product=product, variant=variant, status=C.PENDING
    ).first()
    if pending:
        return pending
    confirmation = AvailabilityConfirmation.objects.create(
        product=product, variant=variant, supplier=supplier, requested_by=by
    )
    what = f"{product.name_original}" + (f" ({variant.label_original})" if variant else "")
    with speaking_to(supplier):  # en anglais pour le fournisseur (§ 10)
        values = {
            "name": supplier.get_short_name(),
            "what": what,
            "url": _url("supplier:confirmations"),
            "site": settings.SITE_NAME,
        }
        notifications.email_user(
            supplier.email,
            gettext("Disponibilité à confirmer – %(site)s") % values,
            gettext(
                "Bonjour %(name)s,\n\nMerci de confirmer la disponibilité, le stock et le prix "
                "d'achat de : %(what)s.\n\n%(url)s\n\n%(site)s"
            )
            % values,
            user=supplier,
        )
    return confirmation


def _reference_price(product, variant):
    if variant is not None and variant.price_cny is not None:
        return variant.price_cny
    return product.price_cny


@transaction.atomic
def confirm_availability(product, variant, supplier, *, available, stock=None, price_cny=None, note=""):
    """Réponse du fournisseur, demandée ou spontanée.

    Disponible : la date de confirmation et le stock de la variante sont mis à jour ; un prix
    d'achat différent de la fiche ne la modifie pas et attend la décision de l'entreprise
    (RG-CAT-02). Rupture : la vente de la variante s'arrête aussitôt (RG-CAT-05).
    """
    if product.supplier_id != supplier.pk:
        raise SourcingError(gettext("Cette fiche n'est pas la vôtre."))
    if variant is not None and variant.product_id != product.pk:
        raise SourcingError(gettext("Cette option n'appartient pas à la fiche."))
    if available and stock is None:
        raise SourcingError(gettext("Indiquez le stock disponible."))
    now = timezone.now()
    confirmation = (
        AvailabilityConfirmation.objects.select_for_update()
        .filter(product=product, variant=variant, status=C.PENDING)
        .first()
    ) or AvailabilityConfirmation(product=product, variant=variant, supplier=supplier)
    confirmation.status = C.AVAILABLE if available else C.OUT_OF_STOCK
    confirmation.answered_at = now
    confirmation.stock = stock if available else 0
    confirmation.price_cny = price_cny if available else None
    confirmation.note = (note or "")[:255]
    reference = _reference_price(product, variant)
    if available and price_cny is not None and price_cny != reference:
        confirmation.price_review = PR.PENDING
    confirmation.save()

    if available:
        target = variant or product
        target.confirmed_at, target.stock = now, stock
        fields = ["confirmed_at", "stock"]
        if variant is not None:
            variant.out_of_stock = False
            fields.append("out_of_stock")
        else:
            fields.append("updated_at")
        target.save(update_fields=fields)
        if confirmation.price_review == PR.PENDING:
            notifications.email_team(
                f"Nouveau prix d'achat à examiner : {product}",
                f"{supplier.get_short_name()} annonce {price_cny} CNY au lieu de {reference} CNY "
                f"pour « {variant or product} ». La fiche ne change pas tant que vous n'avez pas décidé.\n\n"
                f"{_url('company:product', product.pk)}",
                permission="catalog.change_product",
            )
    else:
        mark_out_of_stock(product, variant, by=supplier)
    return confirmation


def mark_out_of_stock(product, variant, *, by):
    """Rupture : la variante n'est plus vendue ; sans variante vendable, la fiche est suspendue."""
    if variant is not None:
        variant.out_of_stock, variant.stock = True, 0
        variant.save(update_fields=["out_of_stock", "stock"])
    else:
        product.stock = 0
        product.save(update_fields=["stock", "updated_at"])
    sellable = product.variants.filter(is_active=True, out_of_stock=False).exists()
    if product.status == Product.Status.PUBLISHED and (variant is None or not sellable):
        try:
            change_status(
                product, Product.Status.SUSPENDED, by=by, note="Rupture signalée par le fournisseur"
            )
        except TransitionError:  # pragma: no cover - publiée → suspendue est toujours permis
            pass
    notifications.email_team(
        f"Rupture : {product}",
        f"{by.get_short_name()} signale une rupture pour « {variant or product} ». "
        f"La vente est arrêtée.\n\n{_url('company:product', product.pk)}",
        permission="catalog.change_product",
    )


@transaction.atomic
def accept_supplier_price(confirmation, by):
    """L'entreprise adopte le nouveau prix d'achat : historique, puis recalcul du prix de vente."""
    confirmation = AvailabilityConfirmation.objects.select_for_update().get(pk=confirmation.pk)
    if confirmation.price_review != PR.PENDING:
        raise SourcingError("Ce prix a déjà été traité.")
    product = Product.objects.select_for_update().get(pk=confirmation.product_id)
    variant = confirmation.variant
    old = _reference_price(product, variant)
    target = variant or product
    target.price_cny = confirmation.price_cny
    target.save(update_fields=["price_cny"] if variant else ["price_cny", "updated_at"])
    record_price(
        product,
        variant,
        price_cny=confirmation.price_cny,
        source="supplier",
        by=by,
        note=f"Annoncé par {confirmation.supplier.get_short_name()} le {confirmation.answered_at:%d/%m/%Y}",
    )
    if product.status in REPRICED_STATUSES:
        try:
            apply_price(product, PricingContext.load(), by=by)
        except PricingError as exc:
            raise SourcingError(f"Prix d'achat non appliqué : {exc}") from exc
        product.save()
    confirmation.price_review = PR.ACCEPTED
    confirmation.price_reviewed_by, confirmation.price_reviewed_at = by, timezone.now()
    confirmation.save(update_fields=["price_review", "price_reviewed_by", "price_reviewed_at"])
    journal.record(
        journal.Action.PURCHASE_PRICE,
        actor=by,
        obj=product,
        changes={"price_cny": [str(old), str(confirmation.price_cny)]},
        note=str(variant or ""),
    )
    return confirmation


@transaction.atomic
def dismiss_supplier_price(confirmation, by, note=""):
    confirmation = AvailabilityConfirmation.objects.select_for_update().get(pk=confirmation.pk)
    if confirmation.price_review != PR.PENDING:
        raise SourcingError("Ce prix a déjà été traité.")
    confirmation.price_review = PR.DISMISSED
    confirmation.price_reviewed_by, confirmation.price_reviewed_at = by, timezone.now()
    confirmation.save(update_fields=["price_review", "price_reviewed_by", "price_reviewed_at"])
    journal.record(
        journal.Action.PURCHASE_PRICE,
        actor=by,
        obj=confirmation.product,
        changes={"price_review": [PR.PENDING, PR.DISMISSED]},
        note=note or "Nouveau prix écarté",
    )
    return confirmation
