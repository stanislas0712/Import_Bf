"""API v1 (lecture) : la même base pour l'application mobile de la phase 2.

Droits contrôlés côté serveur (RG-ACC-05) :
- catalogue : public, produits publiés seulement ;
- commandes et messages : la personne connectée ne voit que les siens ; ceux d'un autre
  renvoient 404, comme sur le site (RG-ACC-03).
Authentification par la session du site (avec CSRF pour les écritures) ; l'authentification
de l'application mobile viendra avec elle, en phase 2.
"""

from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from apps.catalogue.models import Category, ProductVariant
from apps.catalogue.views import published_products
from apps.commandes.models import Order
from apps.notifications.models import Notification

from . import serializers


class CatalogMixin:
    permission_classes = [permissions.AllowAny]
    throttle_classes = [AnonRateThrottle, UserRateThrottle]


class CategoryList(CatalogMixin, generics.ListAPIView):
    serializer_class = serializers.CategorySerializer
    pagination_class = None

    def get_queryset(self):
        return Category.objects.filter(is_active=True).select_related("parent").order_by("position", "name")


class ProductList(CatalogMixin, generics.ListAPIView):
    """?categorie=<slug> (sous-catégories comprises) et ?q=<texte>."""

    serializer_class = serializers.ProductSerializer

    def get_queryset(self):
        # Sans adresse (slug), une fiche n'a pas de page : elle n'est pas listée.
        products = published_products().filter(slug__isnull=False).order_by("-published_at", "-pk")
        slug = self.request.query_params.get("categorie")
        if slug:
            category = Category.objects.filter(slug=slug, is_active=True).first()
            if category is None:
                return products.none()
            ids = [category.pk, *category.children.filter(is_active=True).values_list("pk", flat=True)]
            products = products.filter(category_id__in=ids)
        q = self.request.query_params.get("q", "").strip()[:100]
        if q:
            products = products.filter(
                Q(name__unaccent__icontains=q)
                | Q(description__unaccent__icontains=q)
                | Q(category__name__unaccent__icontains=q)
            )
        return products


class ProductDetail(CatalogMixin, generics.RetrieveAPIView):
    serializer_class = serializers.ProductDetailSerializer
    lookup_field = "slug"

    def get_queryset(self):
        # Photos et paliers : déjà préchargés par published_products().
        return published_products().prefetch_related(
            Prefetch("variants", queryset=ProductVariant.objects.select_related("product").order_by("pk")),
        )


class OrderList(generics.ListAPIView):
    serializer_class = serializers.OrderSerializer
    throttle_classes = [UserRateThrottle]

    def get_queryset(self):
        return Order.objects.filter(client=self.request.user).prefetch_related("items")


class OrderDetail(generics.RetrieveAPIView):
    serializer_class = serializers.OrderDetailSerializer
    throttle_classes = [UserRateThrottle]
    lookup_field = "number"

    def get_queryset(self):
        return Order.objects.filter(client=self.request.user).prefetch_related(
            "items", "status_logs", "deliveries"
        )


class NotificationList(generics.ListAPIView):
    serializer_class = serializers.NotificationSerializer
    throttle_classes = [UserRateThrottle]

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def notification_read(request, pk):
    note = get_object_or_404(Notification, pk=pk, user=request.user)
    if note.read_at is None:
        note.read_at = timezone.now()
        note.save(update_fields=["read_at"])
    return Response(serializers.NotificationSerializer(note).data)
