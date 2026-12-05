from django.conf import settings
from django.core.cache import cache

from .models import Category


def storefront(request):
    """Menu des catégories, nom du site et nombre d'articles du panier, sur toutes les pages."""
    menu = cache.get("storefront:menu")
    if menu is None:
        menu = [
            {"category": c, "children": [ch for ch in c.children.all() if ch.is_active]}
            for c in Category.objects.filter(parent__isnull=True, is_active=True)
            .prefetch_related("children")
            .order_by("position", "name")
        ]
        cache.set("storefront:menu", menu, 300)
    cart = request.session.get("cart", {}) if hasattr(request, "session") else {}
    return {
        "SITE_NAME": settings.SITE_NAME,
        "menu_categories": menu,
        "cart_count": sum(line.get("qty", 0) for line in cart.values()),
    }
