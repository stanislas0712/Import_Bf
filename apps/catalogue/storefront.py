"""Prix affichés aux clients : prix de base, variantes et paliers dégressifs."""

from decimal import ROUND_CEILING, Decimal

from .models import Product

DEFAULT_ROUND_STEP = 50


def rounding_step(product: Product) -> int:
    """Arrondi du back-office utilisé lors du dernier calcul de prix du produit.

    Les produits calculés avant l'enregistrement de cette valeur prennent celle
    des paramètres en vigueur ; le prochain recalcul l'enregistre.
    """
    step = (product.pricing_breakdown or {}).get("rounding_step")
    if step:
        return int(step)
    from apps.backoffice.models import PricingSettings

    current = PricingSettings.current()
    return current.rounding_step_xof if current else DEFAULT_ROUND_STEP


def _round_up(value: Decimal, step: int) -> int:
    return int((value / step).to_integral_value(rounding=ROUND_CEILING) * step)


def base_price(product: Product, variant=None) -> int | None:
    if variant is not None and variant.effective_price_xof is not None:
        return variant.effective_price_xof
    return product.price_xof


def max_discount(product: Product) -> Decimal:
    """Remise maximale sans vendre à perte.

    Le prix vaut au moins coût × (1 + m) ; une remise r garde le prix au-dessus du
    coût tant que r ≤ m / (1 + m). m est lu dans le détail du dernier calcul.
    """
    m = (product.pricing_breakdown or {}).get("m")
    if m is None:
        return Decimal("0")
    m = Decimal(m)
    return m / (1 + m)


def effective_discount(product: Product, tier) -> Decimal:
    return min(tier.discount_rate, max_discount(product))


def tier_for(product: Product, quantity: int):
    """Le palier le plus avantageux atteint par la quantité, ou None."""
    best = None
    for tier in product.price_tiers.all():
        if quantity >= tier.min_qty:
            best = tier
    return best


def unit_price(product: Product, quantity: int, variant=None) -> int:
    price = base_price(product, variant)
    tier = tier_for(product, quantity)
    if tier is None:
        return price
    return _round_up(Decimal(price) * (1 - effective_discount(product, tier)), rounding_step(product))


def tier_table(product: Product, variant=None):
    """Lignes « quantité → prix unitaire » pour l'encadré de prix (comme un grossiste)."""
    price = base_price(product, variant)
    tiers = list(product.price_tiers.all())
    rows = []
    start = product.min_order_qty
    for tier in tiers:
        if tier.min_qty > start:
            rows.append({"min": start, "max": tier.min_qty - 1, "price": unit_price(product, start, variant)})
        start = max(start, tier.min_qty)
    rows.append({"min": start, "max": None, "price": unit_price(product, start, variant)})
    return rows if price is not None else []


def lowest_price(product: Product) -> int | None:
    """Prix unitaire au meilleur palier : sert d'« à partir de » sur les cartes produits."""
    tiers = list(product.price_tiers.all())
    if not tiers or product.price_xof is None:
        return product.price_xof
    return unit_price(product, tiers[-1].min_qty)
