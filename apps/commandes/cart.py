"""Panier stocké en session : accessible aux visiteurs, conservé à la connexion."""

from dataclasses import dataclass

from apps.catalogue.models import Product, ProductVariant
from apps.catalogue.storefront import effective_discount, tier_for, unit_price

SESSION_KEY = "cart"
MAX_QTY = 10_000


@dataclass
class CartLine:
    key: str
    product: Product
    variant: ProductVariant | None
    quantity: int

    @property
    def unit_price_xof(self):
        return unit_price(self.product, self.quantity, self.variant)

    @property
    def line_total_xof(self):
        return self.unit_price_xof * self.quantity

    @property
    def tier(self):
        return tier_for(self.product, self.quantity)

    @property
    def discount_rate(self):
        """Réduction réellement appliquée : celle du palier, plafonnée pour ne pas vendre à perte."""
        return effective_discount(self.product, self.tier) if self.tier else 0

    @property
    def available_now(self):
        """RG-DEV-01 : confirmé récemment par le fournisseur, donc payable tout de suite."""
        from .devis import is_available_now

        return is_available_now(self.product, self.variant)

    @property
    def below_minimum(self):
        return self.quantity < self.product.min_order_qty


class Cart:
    def __init__(self, request):
        self.session = request.session
        self.data = self.session.get(SESSION_KEY, {})

    @staticmethod
    def make_key(product_id, variant_id=None):
        return f"{product_id}:{variant_id or 0}"

    def _save(self):
        self.session[SESSION_KEY] = self.data
        self.session.modified = True

    def add(self, product, quantity, variant=None):
        key = self.make_key(product.pk, variant.pk if variant else None)
        current = self.data.get(key, {}).get("qty", 0)
        self.data[key] = {
            "product": product.pk,
            "variant": variant.pk if variant else None,
            "qty": min(current + quantity, MAX_QTY),
        }
        self._save()

    def set(self, key, quantity):
        if key not in self.data:
            return
        if quantity <= 0:
            del self.data[key]
        else:
            self.data[key]["qty"] = min(quantity, MAX_QTY)
        self._save()

    def remove(self, key):
        self.data.pop(key, None)
        self._save()

    def clear(self):
        self.data = {}
        self._save()

    @property
    def count(self):
        return sum(line["qty"] for line in self.data.values())

    def lines(self):
        """Lignes du panier pour des produits encore publiés (les autres sont retirées)."""
        product_ids = {line["product"] for line in self.data.values()}
        products = {
            p.pk: p
            for p in Product.objects.filter(pk__in=product_ids, status=Product.Status.PUBLISHED)
            .select_related("category")
            .prefetch_related("price_tiers", "images")
        }
        variant_ids = {line["variant"] for line in self.data.values() if line["variant"]}
        variants = {
            v.pk: v
            for v in ProductVariant.objects.filter(pk__in=variant_ids, is_active=True, out_of_stock=False)
        }
        result, stale = [], []
        for key, line in self.data.items():
            product = products.get(line["product"])
            variant = variants.get(line["variant"]) if line["variant"] else None
            if product is None or (line["variant"] and variant is None):
                stale.append(key)
                continue
            if variant is not None:
                variant.product = product
            result.append(CartLine(key=key, product=product, variant=variant, quantity=line["qty"]))
        if stale:
            for key in stale:
                del self.data[key]
            self._save()
        return result

    def subtotal(self, lines=None):
        return sum(line.line_total_xof for line in (lines if lines is not None else self.lines()))
