import logging
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html

from apps.catalogue import formats

register = template.Library()
logger = logging.getLogger(__name__)

# Icône du pack Vecteezy (static/icones/sprite.svg, construit par `manage.py build_icons`)
# selon un mot du slug de la catégorie. L'ordre compte : la première correspondance l'emporte.
CATEGORY_ICONS = {
    "telephone": "mobile-screen-button",
    "ecouteur": "headphones",
    "chargeur": "plug-circle-bolt",
    "mode": "shirt",
    "sac": "bag-shopping",
    "montre": "clock",
    "cosmetique": "wand-magic-sparkles",
    "beaute": "wand-magic-sparkles",
    "electromenager": "blender",
    "cuisine": "kitchen-set",
    "moto": "motorcycle",
}
DEFAULT_CATEGORY_ICON = "box-open"
# Rendue en production à la place d'un nom inconnu (l'erreur part dans le journal).
FALLBACK_ICON = "tag"
# Icônes appelées depuis le code Python ou réservées (photo absente).
# Frise de suivi d'une commande : une icône par étape (libellé + icône + couleur).
ORDER_STEP_ICONS = {
    "pending_payment": "hourglass-half",
    "paid": "wallet",
    "processing": "plane",
    "awaiting_delivery": "store",
    "delivered": "handshake",
}
# Pastilles de statut d'une commande : les étapes de la frise, plus les autres statuts.
ORDER_STATUS_ICONS = {
    **ORDER_STEP_ICONS,
    "draft": "receipt",
    "to_confirm": "clock",
    "completed": "circle-check",
    "cancelled": "ban",
    "expired": "hourglass-half",
    "disputed": "comment-dots",
    "refunding": "money-bill-wave",
    "refunded": "receipt",
    "unavailable": "circle-xmark",
}
# Espace gestionnaire : une icône par statut de produit (tuiles et pastilles).
PRODUCT_STATUS_ICONS = {
    "proposed": "paper-plane",
    "in_review": "magnifying-glass",
    "priced": "circle-check",
    "published": "store",
    "suspended": "circle-pause",
    "rejected": "circle-xmark",
    "withdrawn": "ban",
}
EXTRA_ICONS = {
    "check",
    "image",
    "boxes-stacked",
    *ORDER_STATUS_ICONS.values(),
    *PRODUCT_STATUS_ICONS.values(),
}

SPRITE = "icones/sprite.svg"
PREFIX = "ic-"


@lru_cache
def available_icons() -> frozenset:
    path = finders.find(SPRITE)
    if not path:
        return frozenset()
    return frozenset(re.findall(rf'<symbol id="{PREFIX}([^"]+)"', Path(path).read_text("utf8")))


@register.simple_tag
def icon(name, css_class="", label=""):
    """Icône du sprite : {% icon "cart-shopping" %}, {% icon "check" "icon-sm" %}.

    Décorative par défaut (masquée aux lecteurs d'écran) ; avec label, elle est annoncée.
    Nom inconnu : erreur en développement et en test, icône neutre + journal en production.
    """
    if name not in available_icons():
        if getattr(settings, "ICONS_STRICT", settings.DEBUG):
            raise template.TemplateSyntaxError(
                f"Icône inconnue « {name} » : l’ajouter puis lancer `manage.py build_icons`."
            )
        logger.error("Icône inconnue : %s", name)
        name = FALLBACK_ICON
    classes = f"icon {css_class}".strip()
    if label:
        return format_html(
            '<svg class="{}" role="img" aria-label="{}" focusable="false"><use href="{}#{}{}"></use></svg>',
            classes,
            label,
            static(SPRITE),
            PREFIX,
            name,
        )
    return format_html(
        '<svg class="{}" aria-hidden="true" focusable="false"><use href="{}#{}{}"></use></svg>',
        classes,
        static(SPRITE),
        PREFIX,
        name,
    )


@register.filter
def fcfa(value):
    """12500 → « 12 500 FCFA » (espace fine insécable, espace insécable avant FCFA)."""
    return formats.fcfa(value)


@register.filter
def nombre(value):
    """12500 → « 12 500 », sans l'unité (bornes d'une fourchette de prix)."""
    return formats.nombre(value)


@register.filter
def montant(value):
    """« 4377.50 » → « 4 377,50 FCFA » : poste d'un calcul de prix, au centime."""
    return formats.montant(value)


@register.filter
def pct(value):
    """Fraction → pourcentage : 0.0500 → « 5 % » (espace insécable avant %)."""
    if value in (None, ""):
        return "—"
    percent = (Decimal(str(value)) * 100).normalize()
    return f"{format(percent, 'f').replace('.', ',')}\u00a0%"


@register.filter
def ecart(value):
    """Écart signé à une décimale : 0.04827 → « +4,8 % » ; -0.02 → « −2 % »."""
    if value in (None, ""):
        return "—"
    percent = (Decimal(str(value)) * 100).quantize(Decimal("0.1"))
    sign = "+" if percent > 0 else ("\u2212" if percent < 0 else "")
    text = format(abs(percent).normalize(), "f").replace(".", ",")
    return f"{sign}{text}\u00a0%"


@register.filter
def yuan(value):
    """Montant en yuans, au centime, virgule décimale : 152 → « ¥ 152,00 »."""
    if value in (None, ""):
        return "—"
    amount = Decimal(str(value)).quantize(Decimal("0.01"))
    sign = "\u2212" if amount < 0 else ""
    return f"{sign}¥\u00a0{format(abs(amount), 'f').replace('.', ',')}"


@register.filter
def fr_typo(value):
    """Typographie française : espaces insécables, apostrophe ’, tiret – des intervalles."""
    return formats.fr_typo(str(value)) if value not in (None, "") else value


@register.filter
def num(value):
    """Decimal sans zéros inutiles, virgule décimale : 1.500 → « 1,5 »."""
    if value in (None, ""):
        return ""
    return format(value.normalize(), "f").replace(".", ",")


@register.filter
def pluriel(value, suffix="s"):
    """Pluriel à la française : 0 et 1 au singulier (« 0 produit »), « s » à partir de 2.

    Le filtre pluralize de Django écrirait « 0 produits ».
    """
    try:
        return suffix if abs(int(value)) >= 2 else ""
    except (TypeError, ValueError):
        return ""


@register.filter
def order_icon(status):
    """Icône d'un statut de commande : {% icon order.status|order_icon %}."""
    return ORDER_STATUS_ICONS.get(status, FALLBACK_ICON)


@register.filter
def cat_icon(category):
    """Nom de l'icône de la catégorie, à passer à {% icon %}."""
    slug = getattr(category, "slug", "") or ""
    for key, name in CATEGORY_ICONS.items():
        if key in slug:
            return name
    return DEFAULT_CATEGORY_ICON


@register.filter
def numeros(page):
    """Numéros de page autour de la page courante : 1 2 3 … 9 10."""
    return page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)


@register.simple_tag(takes_context=True)
def query_with(context, **kwargs):
    """Querystring actuelle avec des paramètres remplacés (tri, page…)."""
    params = context["request"].GET.copy()
    params.pop("page", None)
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode()
