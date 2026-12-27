"""Circuit d'une fiche produit et recalcul des prix.

Proposée → En révision → Prix calculé → Publiée ⇄ Suspendue → Retirée
                ↘ Refusée / renvoyée au gestionnaire

Une fiche créée depuis une proposition du fournisseur (apps/sourcing) commence « En révision ».
Chaque nouveau prix d'achat ou de vente est inscrit dans PriceHistory (RG-CAT-04).
"""

import logging

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.journal import services as journal

from .models import PriceHistory, Product, ProductStatusLog
from .pricing import PricingContext, PricingError, compute_price

logger = logging.getLogger(__name__)

S = Product.Status

ALLOWED_TRANSITIONS = {
    S.PROPOSED: {S.IN_REVIEW, S.REJECTED},
    S.IN_REVIEW: {S.PRICED, S.PROPOSED, S.REJECTED},
    S.PRICED: {S.PUBLISHED, S.IN_REVIEW},
    S.PUBLISHED: {S.SUSPENDED, S.WITHDRAWN},
    S.SUSPENDED: {S.PUBLISHED, S.IN_REVIEW, S.WITHDRAWN},
    S.REJECTED: {S.PROPOSED},
    S.WITHDRAWN: {S.IN_REVIEW},
}

# Passages décidés par l'agence que le gestionnaire doit comprendre : motif obligatoire,
# affiché dans son espace.
REASON_REQUIRED = {
    (S.IN_REVIEW, S.PROPOSED),
    (S.PROPOSED, S.REJECTED),
    (S.IN_REVIEW, S.REJECTED),
    (S.PUBLISHED, S.WITHDRAWN),
    (S.SUSPENDED, S.WITHDRAWN),
}

# Statuts dont le prix suit automatiquement les changements de taux et de paramètres.
REPRICED_STATUSES = (S.PRICED, S.PUBLISHED, S.SUSPENDED)


class TransitionError(Exception):
    pass


def record_price(product, variant=None, *, price_cny=None, price_xof=None, source, by=None, note=""):
    """Inscrit un nouveau prix dans l'historique (RG-CAT-04)."""
    if price_cny is None and price_xof is None:
        return None
    return PriceHistory.objects.create(
        product=product,
        variant=variant,
        price_cny=price_cny,
        price_xof=price_xof,
        source=source,
        changed_by=by,
        note=note[:255],
    )


def apply_price(product: Product, ctx: PricingContext, by=None) -> int | None:
    """Calcule et enregistre le prix du produit et de ses variantes. Renvoie l'ancien prix.

    Chaque prix de vente qui change est inscrit dans l'historique, avec son auteur
    (aucun pour un recalcul automatique après un changement de taux ou de paramètres).
    """
    old_price = product.price_xof
    dims = (product.length_cm, product.width_cm, product.height_cm)
    result = compute_price(
        price_cny=product.price_cny,
        weight_kg=product.weight_kg,
        dimensions_cm=dims,
        category=product.category,
        ctx=ctx,
    )
    product.price_xof = result.price_xof
    product.estimated_cost_xof = result.cost_xof
    product.pricing_breakdown = result.breakdown
    product.estimated_days_min = result.days_min
    product.estimated_days_max = result.days_max
    product.priced_at = timezone.now()
    if product.price_xof != old_price:
        record_price(
            product, price_cny=product.price_cny, price_xof=product.price_xof, source="calculation", by=by
        )

    for variant in product.variants.all():
        old_variant_price = variant.price_xof
        if variant.price_cny is None and variant.weight_kg is None:
            variant.price_xof = None  # même prix que le produit
        else:
            variant.price_xof = compute_price(
                price_cny=variant.price_cny if variant.price_cny is not None else product.price_cny,
                weight_kg=variant.weight_kg if variant.weight_kg is not None else product.weight_kg,
                dimensions_cm=dims,
                category=product.category,
                ctx=ctx,
            ).price_xof
        variant.save(update_fields=["price_xof"])
        if variant.price_xof is not None and variant.price_xof != old_variant_price:
            record_price(
                product,
                variant,
                price_cny=variant.price_cny,
                price_xof=variant.price_xof,
                source="calculation",
                by=by,
            )
    return old_price


def unique_product_slug(product: Product) -> str:
    """Slug tiré du nom, sans identifiant ; en cas de doublon, la référence publique."""
    base = slugify(product.name)[:250] or "produit"
    if not Product.objects.filter(slug=base).exclude(pk=product.pk).exists():
        return base
    return f"{base}-{product.reference.lower()}"


def _check_can_publish(product: Product, require_photo: bool = True):
    missing = []
    if not product.name:
        missing.append("nom en français")
    if product.category_id is None:
        missing.append("catégorie")
    if product.price_xof is None:
        missing.append("prix calculé")
    if require_photo and not product.images.exists():
        missing.append("au moins une photo")
    if missing:
        raise TransitionError("Impossible de publier : " + ", ".join(missing) + ".")


@transaction.atomic
def change_status(
    product: Product,
    to_status,
    *,
    by=None,
    note="",
    ctx: PricingContext | None = None,
    require_photo: bool = True,
):
    """Fait passer le produit au statut demandé en vérifiant les règles du circuit."""
    from_status = product.status
    old_price = product.price_xof
    if to_status not in ALLOWED_TRANSITIONS.get(from_status, set()):
        raise TransitionError(f"Passage impossible de « {S(from_status).label} » à « {S(to_status).label} ».")
    note = (note or "").strip()
    if (from_status, to_status) in REASON_REQUIRED and not note:
        raise TransitionError("Indiquez le motif : le gestionnaire le verra dans son espace.")

    if to_status == S.PRICED:
        if product.category_id is None:
            raise TransitionError("Choisir une catégorie avant de calculer le prix.")
        try:
            apply_price(product, ctx or PricingContext.load(), by=by)
        except PricingError as exc:
            raise TransitionError(str(exc)) from exc
        product.price_alert = False
    elif to_status == S.PUBLISHED:
        _check_can_publish(product, require_photo)
        if product.published_at is None:
            product.published_at = timezone.now()
        if not product.slug:
            product.slug = unique_product_slug(product)
    elif to_status == S.IN_REVIEW and by is not None and getattr(by, "is_agency_staff", False):
        product.reviewed_by = by

    product.status = to_status
    product.status_reason = note if to_status in (S.PROPOSED, S.REJECTED, S.SUSPENDED, S.WITHDRAWN) else ""
    product.save()
    ProductStatusLog.objects.create(
        product=product, from_status=from_status, to_status=to_status, changed_by=by, note=note
    )
    changes = {"status": [from_status, to_status]}
    if to_status == S.PRICED:
        changes["price_xof"] = [old_price, product.price_xof]
    journal.record(journal.Action.PRODUCT_STATUS, actor=by, obj=product, changes=changes, note=note)
    return product


def reprice_products(queryset=None):
    """Recalcule les prix après un changement de taux, de fret ou de paramètres.

    Signale (price_alert) les produits dont le prix varie au-delà du seuil, et ceux qui
    n'ont pas pu être recalculés (ex. dimensions absentes en fret maritime) : ces derniers
    gardent leur prix et ne bloquent pas le reste du catalogue.
    Renvoie la liste des produits signalés.
    """
    ctx = PricingContext.load()
    threshold = ctx.settings.price_alert_threshold
    if queryset is None:
        queryset = Product.objects.filter(status__in=REPRICED_STATUSES)
    alerts = []
    for product in queryset.select_related("category").prefetch_related("variants"):
        try:
            with transaction.atomic():
                old = apply_price(product, ctx)
                if old and abs(product.price_xof - old) / old > threshold:
                    product.price_alert = True
                    alerts.append(product)
                product.save()
        except PricingError as exc:
            logger.warning("Prix de %s non recalculé : %s", product.reference, exc)
            Product.objects.filter(pk=product.pk).update(price_alert=True)
            alerts.append(product)
    return alerts
