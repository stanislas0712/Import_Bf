"""Commandes clients : cycle de vie du cahier des charges (§ 3).

    Commandée, acompte en attente → Acompte payé → Transmise à la fournisseuse
    → Achetée en Chine → Expédiée (lot de fret) → Arrivée au Burkina, solde demandé
    → Solde payé → Remise au client
    (Annulée possible avant l'achat en Chine : rupture, ou acompte jamais payé.)

Les montants sont des entiers en FCFA (pas de centimes). Chaque ligne garde
une copie du nom et du prix au moment de la commande, et la commande garde les taux et
réglages de prix utilisés. Dès qu'un paiement existe, montants et lignes sont figés.
"""

import secrets

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class OrderLocked(Exception):
    """Commande figée : un paiement existe, ses montants et ses lignes ne changent plus."""


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_DEPOSIT = "pending_deposit", _("Commandée, acompte en attente")
        DEPOSIT_PAID = "deposit_paid", _("Acompte payé")
        SENT_TO_SUPPLIER = "sent_to_supplier", _("Transmise à la fournisseuse")
        PURCHASED = "purchased", _("Achetée en Chine")
        SHIPPED = "shipped", _("Expédiée")
        ARRIVED = "arrived", _("Arrivée au Burkina, solde demandé")
        BALANCE_PAID = "balance_paid", _("Solde payé")
        DELIVERED = "delivered", _("Remise au client")
        CANCELLED = "cancelled", _("Annulée")

    class Delivery(models.TextChoices):
        PICKUP = "pickup", _("Retrait à l’agence (Ouagadougou)")
        HOME = "home", _("Livraison à domicile")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="orders"
    )
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.PENDING_DEPOSIT, db_index=True
    )
    delivery_method = models.CharField(
        _("mode de remise"), max_length=10, choices=Delivery.choices, default=Delivery.PICKUP
    )
    contact_name = models.CharField(_("nom du destinataire"), max_length=150)
    contact_phone = models.CharField(_("téléphone du destinataire"), max_length=20)
    address = models.CharField(_("adresse de livraison"), max_length=255, blank=True)
    note = models.CharField(_("note du client"), max_length=255, blank=True)

    subtotal_xof = models.PositiveIntegerField(_("sous-total (FCFA)"))
    delivery_fee_xof = models.PositiveIntegerField(_("frais de livraison (FCFA)"), default=0)
    total_xof = models.PositiveIntegerField(_("total (FCFA)"))
    deposit_xof = models.PositiveIntegerField(_("acompte (FCFA)"))
    estimated_days_max = models.PositiveSmallIntegerField(
        _("délai max annoncé (jours)"), null=True, blank=True
    )
    # Taux de change, fret et réglages de prix en vigueur à la commande (identifiants des
    # versions et valeurs), pour justifier chaque montant plus tard.
    pricing_snapshot = models.JSONField(
        _("réglages de prix utilisés"), default=dict, blank=True, editable=False
    )

    created_at = models.DateTimeField(_("commandée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("commande")
        verbose_name_plural = _("commandes")
        ordering = ["-created_at"]
        permissions = [("peut_remettre", _("Peut remettre une commande au client"))]

    def __str__(self):
        return self.number

    AMOUNT_FIELDS = ("subtotal_xof", "delivery_fee_xof", "total_xof", "deposit_xof")

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = "CB-" + secrets.token_hex(4).upper()
        fields = kwargs.get("update_fields")
        if self.pk and (fields is None or set(fields) & set(self.AMOUNT_FIELDS)) and self.is_locked:
            stored = Order.objects.filter(pk=self.pk).values(*self.AMOUNT_FIELDS).first() or {}
            if any(stored.get(name) != getattr(self, name) for name in self.AMOUNT_FIELDS):
                raise OrderLocked(f"{self.number} : montants figés, un paiement a été initié.")
        super().save(*args, **kwargs)

    @property
    def is_locked(self) -> bool:
        return self.pk is not None and self.payments.exists()

    @property
    def balance_xof(self):
        return self.total_xof - self.deposit_xof

    @property
    def item_count(self):
        return sum(item.quantity for item in self.items.all())


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(
        "catalog.Product", verbose_name=_("produit"), on_delete=models.PROTECT, related_name="order_items"
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        verbose_name=_("variante"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_items",
    )
    product_name = models.CharField(_("produit (copie)"), max_length=255)
    variant_label = models.CharField(_("variante (copie)"), max_length=120, blank=True)
    unit_price_xof = models.PositiveIntegerField(_("prix unitaire (FCFA)"))
    quantity = models.PositiveIntegerField(_("quantité"), validators=[MinValueValidator(1)])

    class Meta:
        verbose_name = _("ligne de commande")
        verbose_name_plural = _("lignes de commande")

    def __str__(self):
        return f"{self.quantity} × {self.product_name}"

    def save(self, *args, **kwargs):
        if self.order_id and self.order.is_locked:
            raise OrderLocked(f"{self.order.number} : lignes figées, un paiement a été initié.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.order.is_locked:
            raise OrderLocked(f"{self.order.number} : lignes figées, un paiement a été initié.")
        return super().delete(*args, **kwargs)

    @property
    def line_total_xof(self):
        return self.unit_price_xof * self.quantity


class OrderStatusLog(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_logs")
    from_status = models.CharField(max_length=20, choices=Order.Status.choices, blank=True)
    to_status = models.CharField(max_length=20, choices=Order.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("changement de statut")
        verbose_name_plural = _("historique des statuts")
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.order} : {self.from_status or '—'} → {self.to_status}"


class HandoverCode(models.Model):
    """Code de remise d'une commande (voir remise.py). Seul le haché est stocké."""

    order = models.OneToOneField(
        Order, verbose_name=_("commande"), on_delete=models.CASCADE, related_name="handover_code"
    )
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField(_("expire le"))
    attempts = models.PositiveSmallIntegerField(_("essais"), default=0)
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True)

    class Meta:
        verbose_name = _("code de remise")
        verbose_name_plural = _("codes de remise")

    def __str__(self):
        return f"Code de remise {self.order}"

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def is_blocked(self):
        from .remise import MAX_ATTEMPTS

        return self.attempts >= MAX_ATTEMPTS
