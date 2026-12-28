"""Données exposées par l'API v1 : seulement ce que l'écran client montre déjà.

Jamais : prix d'achat en yuans, fournisseur, coût estimé, détail du calcul, marges, code de remise
(cahier v2, § 3 et RG-LIV-01). Les montants restent des entiers en FCFA.
"""

from django.urls import reverse
from rest_framework import serializers

from apps.catalogue import storefront
from apps.catalogue.models import Category, Product
from apps.commandes.models import Order
from apps.notifications.models import Notification


class CategorySerializer(serializers.ModelSerializer):
    parent = serializers.SlugRelatedField(slug_field="slug", read_only=True)

    class Meta:
        model = Category
        fields = ["name", "slug", "parent"]


def _image(product, request, thumbnail=True):
    images = list(product.images.all())
    if not images:
        return None
    file = (images[0].thumbnail or images[0].image) if thumbnail else images[0].image
    return request.build_absolute_uri(file.url) if file else None


class ProductSerializer(serializers.ModelSerializer):
    category = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    from_price_xof = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()
    web_url = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "reference",
            "slug",
            "name",
            "category",
            "price_xof",
            "from_price_xof",
            "min_order_qty",
            "estimated_days_min",
            "estimated_days_max",
            "image",
            "web_url",
        ]

    def get_from_price_xof(self, product):
        return storefront.lowest_price(product)

    def get_image(self, product):
        return _image(product, self.context["request"])

    def get_web_url(self, product):
        return self.context["request"].build_absolute_uri(reverse("catalog:product", args=[product.slug]))


class ProductDetailSerializer(ProductSerializer):
    images = serializers.SerializerMethodField()
    variants = serializers.SerializerMethodField()
    price_tiers = serializers.SerializerMethodField()

    class Meta(ProductSerializer.Meta):
        fields = [*ProductSerializer.Meta.fields, "description", "images", "variants", "price_tiers"]

    def get_images(self, product):
        request = self.context["request"]
        return [
            {"url": request.build_absolute_uri(i.image.url), "alt": i.alt_text or product.name}
            for i in product.images.all()
            if i.image
        ]

    def get_variants(self, product):
        return [
            {"id": v.pk, "label": v.label or v.label_original, "price_xof": v.effective_price_xof}
            for v in product.variants.all()
            if v.can_be_sold
        ]

    def get_price_tiers(self, product):
        return [
            {"min_qty": row["min"], "max_qty": row["max"], "unit_price_xof": row["price"]}
            for row in storefront.tier_table(product)
        ]


class OrderSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")
    items_count = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["number", "status", "status_label", "total_xof", "created_at", "items_count"]

    def get_items_count(self, order):
        return sum(item.quantity for item in order.items.all())


class OrderDetailSerializer(OrderSerializer):
    delivery_method_label = serializers.CharField(source="get_delivery_method_display")
    items = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    parcels = serializers.SerializerMethodField()
    deliveries = serializers.SerializerMethodField()

    class Meta(OrderSerializer.Meta):
        fields = [
            *OrderSerializer.Meta.fields,
            "delivery_method",
            "delivery_method_label",
            "subtotal_xof",
            "delivery_fee_xof",
            "items",
            "history",
            "parcels",
            "deliveries",
        ]

    def get_items(self, order):
        return [
            {
                "product": item.product_name,
                "variant": item.variant_label,
                "quantity": item.quantity,
                "unit_price_xof": item.unit_price_xof,
            }
            for item in order.items.all()
        ]

    def get_history(self, order):
        return [
            {"status": log.to_status, "label": log.get_to_status_display(), "at": log.created_at}
            for log in order.status_logs.all()
        ]

    def get_parcels(self, order):
        from apps.expeditions.services import client_parcels

        return [
            {
                "number": row["parcel"].number,
                "status": row["parcel"].get_status_display(),
                "products": row["products"],
            }
            for row in client_parcels(order)
        ]

    def get_deliveries(self, order):
        return [
            {"number": d.number, "status": d.get_status_display(), "delivered_at": d.delivered_at}
            for d in order.deliveries.all()
        ]


class NotificationSerializer(serializers.ModelSerializer):
    read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "title", "body", "url", "read", "read_at", "created_at"]

    def get_read(self, note):
        return note.read_at is not None
