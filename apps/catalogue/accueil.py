"""Données de l'accueil : diapositives du héro, catégories en bento, chiffres réels.

Rien n'est inventé : chaque nombre affiché vient de la base. Les compteurs (commandes
remises, produits en ligne, délai constaté) ne s'affichent qu'une fois assez de commandes
remises pour être parlants (MIN_DELIVERED).
"""

from statistics import mean

from django.core.cache import cache
from django.db.models import Count, Min

from .models import Category, Product

MIN_DELIVERED = 30
# Délai moyen calculé sur les dernières commandes remises.
DELAY_SAMPLE = 200
STATS_CACHE_KEY = "accueil:chiffres"
STATS_CACHE_SECONDS = 3600
HERO_CATEGORIES = 3


def _category_ids(category):
    return [category.pk, *[c.pk for c in category.children.all() if c.is_active]]


def category_summaries(top_categories):
    """Pour chaque catégorie principale : nombre de produits en ligne et prix le plus bas."""
    published = Product.objects.filter(status=Product.Status.PUBLISHED)
    summaries = []
    for category in top_categories:
        data = published.filter(category_id__in=_category_ids(category)).aggregate(
            count=Count("pk"), lowest=Min("price_xof")
        )
        if data["count"]:
            summaries.append({"category": category, **data})
    return summaries


def hero_slides(summaries, has_deals):
    """Diapositives du héro : présentation, prix revendeurs, catégories les plus fournies."""
    slides = [{"kind": "intro"}]
    if has_deals:
        slides.append({"kind": "deals"})
    for summary in sorted(summaries, key=lambda s: -s["count"])[:HERO_CATEGORIES]:
        slides.append({"kind": "category", **summary})
    return slides


def _average_delay_days():
    """Jours entre le paiement et l'arrivée au Burkina, sur les dernières commandes remises."""
    from apps.commandes.models import Order, OrderStatusLog

    S = Order.Status
    # Marchandise au Burkina : « En attente de livraison », ou « Arrivée » avant le lot 6 (E3).
    READY = (S.AWAITING_DELIVERY, "arrived")
    delivered = (
        Order.objects.filter(status__in=(S.DELIVERED, S.COMPLETED))
        .order_by("-updated_at")
        .values_list("pk", flat=True)
    )
    logs = (
        OrderStatusLog.objects.filter(order_id__in=list(delivered[:DELAY_SAMPLE]))
        .filter(to_status__in=(S.PAID, *READY))
        .values_list("order_id", "to_status", "created_at")
    )
    moments = {}
    for order_id, status, at in sorted(logs, key=lambda log: log[2]):
        key = S.PAID if status == S.PAID else "ready"
        moments.setdefault(order_id, {}).setdefault(key, at)
    delays = [
        (m["ready"] - m[S.PAID]).total_seconds() / 86400
        for m in moments.values()
        if S.PAID in m and "ready" in m and m["ready"] > m[S.PAID]
    ]
    return round(mean(delays)) if len(delays) >= MIN_DELIVERED else None


def _compute_stats():
    from apps.commandes.models import Order

    delivered = Order.objects.filter(status__in=(Order.Status.DELIVERED, Order.Status.COMPLETED)).count()
    if delivered < MIN_DELIVERED:
        return None
    return {
        "delivered": delivered,
        "products": Product.objects.filter(status=Product.Status.PUBLISHED).count(),
        "delay_days": _average_delay_days(),
    }


def stats():
    """Chiffres de l'accueil, ou None tant qu'ils ne sont pas significatifs (mis en cache 1 h)."""
    cached = cache.get(STATS_CACHE_KEY, "absent")
    if cached == "absent":
        cached = _compute_stats()
        cache.set(STATS_CACHE_KEY, cached, STATS_CACHE_SECONDS)
    return cached


def top_categories():
    return (
        Category.objects.filter(parent__isnull=True, is_active=True)
        .prefetch_related("children")
        .order_by("position", "name")
    )
