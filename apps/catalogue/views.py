from datetime import timedelta

from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.cache import patch_vary_headers

from . import accueil
from .formats import fcfa
from .models import Category, Product, ProductImage, ProductVariant
from .storefront import (
    has_reseller_tier,
    initial_total,
    lowest_price,
    price_steps,
    reseller_filter,
    tier_table,
    with_price_range,
)

PAGE_SIZE = 24
# Photos qui défilent sur une carte du catalogue.
CARD_PHOTOS = 4
# Badges des cartes : « Arrivée rapide » jusqu'à ce délai maximal annoncé (jours), « Stock
# limité » quand le stock déclaré couvre moins de ce nombre de commandes minimales.
FAST_DAYS = 20
LOW_STOCK_ORDERS = 3

SORTS = {
    "pertinence": "Pertinence",
    "nouveautes": "Nouveautés",
    "prix-asc": "Prix croissant",
    "prix-desc": "Prix décroissant",
    "delai": "Arrivée la plus rapide",
}


def published_products():
    return (
        Product.objects.filter(status=Product.Status.PUBLISHED)
        .select_related("category")
        .prefetch_related(
            Prefetch("images", queryset=ProductImage.objects.order_by("position", "pk")),
            "price_tiers",
        )
    )


# Options du filtre « Délai d'arrivée » : arrivée en N jours au plus (délai maximal annoncé ≤ N).
DELAY_CHOICES = [15, 20, 30, 45, 60, 90]


def _delay_options(products):
    """Options utiles seulement : celles qui gardent au moins un produit sans les garder tous."""
    counts = products.aggregate(
        total=Count("pk"),
        **{f"d{n}": Count("pk", filter=Q(estimated_days_max__lte=n)) for n in DELAY_CHOICES},
    )
    total = counts.pop("total")
    return [
        {"days": n, "count": counts[f"d{n}"]} for n in DELAY_CHOICES if 0 < counts[f"d{n}"] < total
    ], total


def _decorate(products):
    for product in products:
        if not hasattr(product, "from_price"):
            product.from_price = lowest_price(product)
        product.reseller = has_reseller_tier(product)
        product.fast = bool(product.estimated_days_max) and product.estimated_days_max <= FAST_DAYS
        # Stock 0 : non déclaré (le produit en rupture est suspendu, donc absent du catalogue).
        product.low_stock = 0 < product.stock < LOW_STOCK_ORDERS * max(product.min_order_qty, 1)
        imgs = list(product.images.all())
        product.cover = imgs[0] if imgs else None
        product.photos = imgs[:CARD_PHOTOS]
    return products


def _int_param(request, name):
    try:
        value = int(request.GET.get(name, ""))
    except ValueError:
        return None
    return value if value >= 0 else None


def home(request):
    products = published_products()
    categories = accueil.top_categories()
    sections = []
    for category in categories:
        ids = [category.pk, *[c.pk for c in category.children.all() if c.is_active]]
        items = _decorate(list(products.filter(category_id__in=ids).order_by("-published_at")[:8]))
        if items:
            sections.append({"category": category, "products": items})
    deals = _decorate(list(products.filter(reseller_filter()).order_by("?")[:10]))
    summaries = accueil.category_summaries(categories)
    context = {
        "new_arrivals": _decorate(list(products.order_by("-published_at")[:12])),
        "deals": deals,
        "sections": sections,
        "top_categories": categories,
        "bento": summaries,
        "slides": accueil.hero_slides(summaries, bool(deals)),
        "stats": accueil.stats(),
    }
    return render(request, "catalogue/home.html", context)


def product_list(request, slug=None):
    category = None
    products = published_products()
    if slug:
        category = get_object_or_404(Category, slug=slug, is_active=True)
        ids = [category.pk, *category.children.filter(is_active=True).values_list("pk", flat=True)]
        products = products.filter(category_id__in=ids)
    elif request.GET.get("categorie"):
        category = Category.objects.filter(slug=request.GET["categorie"], is_active=True).first()
        if category:
            ids = [category.pk, *category.children.filter(is_active=True).values_list("pk", flat=True)]
            products = products.filter(category_id__in=ids)

    q = request.GET.get("q", "").strip()[:100]
    sort = request.GET.get("tri", "pertinence" if q else "nouveautes")
    if q:
        query = SearchQuery(q, config="french", search_type="websearch")
        vector = SearchVector("name", weight="A", config="french") + SearchVector(
            "description", weight="B", config="french"
        )
        # Accents et majuscules ignorés : « ecouteurs » trouve « Écouteurs » (extension unaccent).
        products = products.annotate(rank=SearchRank(vector, query)).filter(
            Q(rank__gt=0)
            | Q(name__unaccent__icontains=q)
            | Q(description__unaccent__icontains=q)
            | Q(category__name__unaccent__icontains=q)
        )

    # Fourchette affichée sur les cartes : de from_price (meilleur palier) à price_xof.
    # Un produit est gardé si sa fourchette chevauche l'intervalle demandé.
    products = with_price_range(products)
    price_min, price_max = _int_param(request, "prix_min"), _int_param(request, "prix_max")
    if price_min is not None:
        products = products.filter(price_xof__gte=price_min)
    if price_max is not None:
        products = products.filter(from_price__lte=price_max)
    if request.GET.get("revendeur"):
        products = products.filter(reseller_filter())
    delay_options, delay_base_count = _delay_options(products)
    max_days = _int_param(request, "delai")
    if max_days:
        products = products.filter(estimated_days_max__lte=max_days)
        if max_days not in {opt["days"] for opt in delay_options}:
            # Lien ancien ou partagé : l'option choisie reste visible et cochée.
            delay_options = sorted(
                [*delay_options, {"days": max_days, "count": products.count()}], key=lambda o: o["days"]
            )

    order = {
        "nouveautes": ["-published_at"],
        "prix-asc": ["from_price", "price_xof"],
        "prix-desc": ["-price_xof"],
        "delai": ["estimated_days_max", "price_xof"],
        "pertinence": ["-rank", "-published_at"] if q else ["-published_at"],
    }.get(sort, ["-published_at"])
    products = products.order_by(*order)

    page = Paginator(products, PAGE_SIZE).get_page(request.GET.get("page"))
    _decorate(page.object_list)

    params = request.GET.copy()
    params.pop("page", None)
    context = {
        "category": category,
        "subcategories": category.children.filter(is_active=True) if category else None,
        "top_categories": Category.objects.filter(parent__isnull=True, is_active=True),
        "q": q,
        "page": page,
        "sort": sort,
        "sorts": SORTS,
        "price_min": price_min,
        "price_max": price_max,
        "max_days": max_days,
        "delay_options": delay_options,
        "delay_base_count": delay_base_count,
        "reseller": bool(request.GET.get("revendeur")),
        "active_filters": sum(
            1
            for v in (price_min, price_max, max_days, request.GET.get("revendeur"))
            if v not in (None, "", 0)
        ),
        "querystring": params.urlencode(),
    }
    # Filtres, tri et pages via htmx : seuls les résultats et le formulaire (hors bande) sont
    # renvoyés. Une restauration d'historique demande la page entière.
    partial = request.htmx and not request.htmx.history_restore_request
    template = "catalogue/_resultats.html" if partial else "catalogue/product_list.html"
    response = render(request, template, {**context, "oob": partial})
    # Même adresse, deux réponses : le cache du navigateur ne doit pas servir l'une pour l'autre.
    patch_vary_headers(response, ["HX-Request"])
    return response


def product_detail(request, slug):
    product = (
        published_products()
        .prefetch_related(
            Prefetch("variants", queryset=ProductVariant.objects.filter(is_active=True, out_of_stock=False))
        )
        .filter(slug=slug)
        .first()
    )
    if product is None:
        # Ancienne adresse terminée par l'identifiant : redirection permanente.
        moved = get_object_or_404(Product.objects.filter(status=Product.Status.PUBLISHED), legacy_slug=slug)
        return redirect("catalog:product", slug=moved.slug, permanent=True)
    variants = list(product.variants.all())
    first_variant = variants[0] if variants else None
    related = _decorate(
        list(published_products().filter(category=product.category).exclude(pk=product.pk)[:8])
    )
    from apps.commandes.devis import is_available_now
    from apps.commandes.models import SalesBatch
    from apps.commandes.services import quote  # commandes dépend déjà du catalogue

    share_url = request.build_absolute_uri()
    images = list(product.images.all())
    today = timezone.localdate()
    arrival = (
        (
            today + timedelta(days=product.estimated_days_min or product.estimated_days_max),
            today + timedelta(days=product.estimated_days_max),
        )
        if product.estimated_days_max
        else None
    )
    context = {
        "product": product,
        "images": images,
        # build_absolute_uri garde telle quelle une URL déjà complète (stockage S3).
        "og_image": request.build_absolute_uri(images[0].image.url) if images else None,
        "share_url": share_url,
        "variants": variants,
        "tiers": tier_table(product, first_variant),
        "related": related,
        "share_text": f"{product.name} – {fcfa(product.price_xof)} : {share_url}",
        "breadcrumb": _breadcrumb(product.category),
        "initial_unit": price_steps(product, first_variant)[0][1],
        "initial_total": initial_total(product, first_variant),
        "quote": quote(product, first_variant, product.min_order_qty),
        # RG-DEV-01 / 02 : confirmé récemment → commande directe, sinon demande de devis.
        "available_now": is_available_now(product, first_variant),
        # RG-CMD-01 : lot de vente ouvert, avec sa date de clôture.
        "batch": SalesBatch.current(),
        # Commande payée aujourd'hui : arrivée estimée entre ces deux dates.
        "arrival": arrival,
        # Prix unitaires déjà calculés par le serveur, par variante (« » = sans variante).
        "pricing_js": {
            "moq": product.min_order_qty,
            "steps": {
                "": price_steps(product),
                **{str(v.pk): price_steps(product, v) for v in variants},
            },
            "available": {
                "": is_available_now(product, None),
                **{str(v.pk): is_available_now(product, v) for v in variants},
            },
        },
    }
    return render(request, "catalogue/product_detail.html", context)


def _breadcrumb(category):
    chain = []
    while category is not None:
        chain.insert(0, category)
        category = category.parent
    return chain
