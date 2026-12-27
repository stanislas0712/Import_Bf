"""Commandes clients : cycle de vie du cahier des charges (§ 7), paiement unique (§ 5).

    (Brouillon → En attente de confirmation →) En attente de paiement → Payée
    → Achat en attente → Achat confirmé → En préparation → Expédiée → En transit
    → Arrivée au Burkina Faso → En cours de livraison → Livrée → Terminée
    Écarts : Annulée (avant l'achat), Expirée (non payée à temps, RG-PAY-04),
    En litige (après la livraison), En remboursement.

Le client paie une seule fois le total de la commande, figé à la commande. Les montants
sont des entiers en FCFA (pas de centimes). Chaque ligne garde une copie du nom et du prix
au moment de la commande, et la commande garde les taux et réglages de prix utilisés.
Dès qu'un paiement existe, montants et lignes sont figés.
"""

import secrets

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class OrderLocked(Exception):
    """Commande figée : un paiement existe, ses montants et ses lignes ne changent plus."""


class SalesBatch(models.Model):
    """Lot de vente en précommande groupée (cahier v2, RG-CMD-01).

    Les commandes payées pendant qu'un lot est ouvert lui sont rattachées. À sa clôture, la
    plateforme propose les missions d'achat regroupées (RG-CMD-03). Un seul lot ouvert à la fois.
    """

    class Status(models.TextChoices):
        OPEN = "open", _("Ouvert")
        CLOSED = "closed", _("Clôturé")

    name = models.CharField(_("nom"), max_length=80, unique=True)
    closes_at = models.DateTimeField(_("clôture le"))
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("ouvert par"), on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(_("ouvert le"), auto_now_add=True)
    closed_at = models.DateTimeField(_("clôturé le"), null=True, blank=True)

    class Meta:
        verbose_name = _("lot de vente")
        verbose_name_plural = _("lots de vente")
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["status"], condition=models.Q(status="open"), name="un_seul_lot_ouvert"
            ),
        ]

    def __str__(self):
        return self.name

    @classmethod
    def current(cls):
        return cls.objects.filter(status=cls.Status.OPEN).first()

    @property
    def order_count(self) -> int:
        """Commandes reçues : payées et rattachées au lot (RG-CMD-01)."""
        return self.orders.exclude(status__in=Order.UNPAID_STATUSES).count()


class Order(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", _("Brouillon")
        TO_CONFIRM = "to_confirm", _("En attente de confirmation")
        PENDING_PAYMENT = "pending_payment", _("En attente de paiement")
        PAID = "paid", _("Payée")
        PURCHASE_PENDING = "purchase_pending", _("Achat en attente")
        PURCHASE_CONFIRMED = "purchase_confirmed", _("Achat confirmé")
        PREPARING = "preparing", _("En préparation")
        SHIPPED = "shipped", _("Expédiée")
        IN_TRANSIT = "in_transit", _("En transit")
        ARRIVED = "arrived", _("Arrivée au Burkina Faso")
        IN_CUSTOMS = "in_customs", _("En cours de dédouanement")
        CLEARED = "cleared", _("Dédouanée")
        AWAITING_DELIVERY = "awaiting_delivery", _("En attente de livraison")
        OUT_FOR_DELIVERY = "out_for_delivery", _("En cours de livraison")
        DELIVERED = "delivered", _("Livrée")
        COMPLETED = "completed", _("Terminée")
        CANCELLED = "cancelled", _("Annulée")
        # Non payée dans le délai (RG-PAY-04) : un paiement reçu ensuite devient un avoir.
        EXPIRED = "expired", _("Expirée")
        DISPUTED = "disputed", _("En litige")
        REFUNDING = "refunding", _("En remboursement")
        REFUNDED = "refunded", _("Remboursée")
        UNAVAILABLE = "unavailable", _("Produit indisponible")

    class Delivery(models.TextChoices):
        PICKUP = "pickup", _("Retrait à l’agence (Ouagadougou)")
        HOME = "home", _("Livraison à domicile")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="orders"
    )
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.PENDING_PAYMENT, db_index=True
    )
    delivery_method = models.CharField(
        _("mode de remise"), max_length=10, choices=Delivery.choices, default=Delivery.PICKUP
    )
    contact_name = models.CharField(_("nom du destinataire"), max_length=150)
    contact_phone = models.CharField(_("téléphone du destinataire"), max_length=20)
    address = models.CharField(_("adresse de livraison"), max_length=255, blank=True)
    # Zone et son nom au moment de la commande ; les frais sont figés dans delivery_fee_xof.
    delivery_zone = models.ForeignKey(
        "backoffice.DeliveryZone",
        verbose_name=_("zone de livraison"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    delivery_zone_name = models.CharField(_("zone (copie)"), max_length=80, blank=True)
    batch = models.ForeignKey(
        SalesBatch,
        verbose_name=_("lot de vente"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    note = models.CharField(_("note du client"), max_length=255, blank=True)

    subtotal_xof = models.PositiveIntegerField(_("sous-total (FCFA)"))
    delivery_fee_xof = models.PositiveIntegerField(_("frais de livraison (FCFA)"), default=0)
    # Montant unique payé par le client, transport, douane et transit compris.
    total_xof = models.PositiveIntegerField(_("total (FCFA)"))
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

    AMOUNT_FIELDS = ("subtotal_xof", "delivery_fee_xof", "total_xof")
    UNPAID_STATUSES = ("draft", "to_confirm", "pending_payment", "cancelled", "expired")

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
    # Détail du calcul figé à la commande : prix d'achat, taux, paramètres, résultat (RG-PRX-06).
    pricing_detail = models.JSONField(_("détail du calcul"), default=dict, blank=True, editable=False)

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


class InvoiceCounter(models.Model):
    """Dernier numéro de facture émis pour une année : numérotation continue, sans trou."""

    year = models.PositiveSmallIntegerField(primary_key=True)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _("compteur de factures")
        verbose_name_plural = _("compteurs de factures")

    def __str__(self):
        return f"{self.year} : {self.last}"


class Invoice(models.Model):
    """Facture d'une commande payée. Émise une fois, jamais modifiée ni supprimée.

    Le contenu (vendeur, client, lignes, montants, paiements) est copié à l'émission : la
    facture reste identique même si la fiche produit ou le compte client changent ensuite.
    """

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    order = models.OneToOneField(
        Order, verbose_name=_("commande"), on_delete=models.PROTECT, related_name="invoice", editable=False
    )
    issued_at = models.DateTimeField(_("émise le"), default=timezone.now, editable=False)
    total_xof = models.PositiveIntegerField(_("total (FCFA)"), editable=False)
    content = models.JSONField(_("contenu"), default=dict, editable=False)

    class Meta:
        verbose_name = _("facture")
        verbose_name_plural = _("factures")
        ordering = ["-issued_at"]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise OrderLocked(f"Facture {self.number} : modification interdite.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise OrderLocked(f"Facture {self.number} : suppression interdite.")


class CreditNoteCounter(models.Model):
    """Dernier numéro d'avoir émis pour une année : numérotation continue, sans trou."""

    year = models.PositiveSmallIntegerField(primary_key=True)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _("compteur d'avoirs")
        verbose_name_plural = _("compteurs d'avoirs")

    def __str__(self):
        return f"{self.year} : {self.last}"


class CreditNote(models.Model):
    """Facture d'avoir : constate un remboursement, total ou partiel, d'une commande facturée.

    La facture d'origine n'est jamais modifiée ; l'avoir la corrige. Émis une fois, jamais
    modifié ni supprimé, contenu copié à l'émission comme pour la facture.
    """

    class Mode(models.TextChoices):
        CREDIT = "credit", _("Avoir sur une prochaine commande")
        MOBILE_MONEY = "manual", _("Remboursement Mobile Money")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    invoice = models.ForeignKey(
        Invoice,
        verbose_name=_("facture corrigée"),
        on_delete=models.PROTECT,
        related_name="credit_notes",
        editable=False,
    )
    issued_at = models.DateTimeField(_("émis le"), default=timezone.now, editable=False)
    amount_xof = models.PositiveIntegerField(_("montant (FCFA)"), editable=False)
    mode = models.CharField(_("mode"), max_length=10, choices=Mode.choices, editable=False)
    reason = models.CharField(_("motif"), max_length=255, editable=False)
    content = models.JSONField(_("contenu"), default=dict, editable=False)

    class Meta:
        verbose_name = _("facture d'avoir")
        verbose_name_plural = _("factures d'avoir")
        ordering = ["-issued_at"]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise OrderLocked(f"Avoir {self.number} : modification interdite.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise OrderLocked(f"Avoir {self.number} : suppression interdite.")


class Quotation(models.Model):
    """Devis (cahier v2, § 4) : pour un panier dont une variante est à confirmer (RG-DEV-02, 05).

    Demandé par le client, envoyé par l'entreprise une fois la disponibilité confirmée : prix,
    taux et quantités sont alors figés pour `quote_validity_hours` heures (RG-DEV-03, RG-PRX-03).
    Le client l'accepte en le payant : l'accepter crée la commande à ces prix (RG-DEV-04).
    """

    class Status(models.TextChoices):
        REQUESTED = "requested", _("Demandé")
        SENT = "sent", _("Envoyé")
        ACCEPTED = "accepted", _("Accepté")
        EXPIRED = "expired", _("Expiré")
        CANCELLED = "cancelled", _("Annulé")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("client"),
        on_delete=models.PROTECT,
        related_name="quotations",
    )
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.REQUESTED, db_index=True
    )
    delivery_method = models.CharField(
        _("mode de remise"), max_length=10, choices=Order.Delivery.choices, default=Order.Delivery.PICKUP
    )
    contact_name = models.CharField(_("nom du destinataire"), max_length=150)
    contact_phone = models.CharField(_("téléphone du destinataire"), max_length=20)
    address = models.CharField(_("adresse de livraison"), max_length=255, blank=True)
    delivery_zone = models.ForeignKey(
        "backoffice.DeliveryZone",
        verbose_name=_("zone de livraison"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quotations",
    )
    note = models.CharField(_("note du client"), max_length=255, blank=True)

    subtotal_xof = models.PositiveIntegerField(_("sous-total (FCFA)"), null=True, blank=True)
    delivery_fee_xof = models.PositiveIntegerField(_("frais de livraison (FCFA)"), null=True, blank=True)
    total_xof = models.PositiveIntegerField(_("total (FCFA)"), null=True, blank=True)
    estimated_days_max = models.PositiveSmallIntegerField(
        _("délai max annoncé (jours)"), null=True, blank=True
    )
    pricing_snapshot = models.JSONField(
        _("réglages de prix utilisés"), default=dict, blank=True, editable=False
    )

    sent_at = models.DateTimeField(_("envoyé le"), null=True, blank=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("envoyé par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    expires_at = models.DateTimeField(_("valable jusqu’au"), null=True, blank=True, db_index=True)
    order = models.OneToOneField(
        Order,
        verbose_name=_("commande"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quotation",
    )
    cancel_reason = models.CharField(_("motif d’annulation"), max_length=255, blank=True)
    created_at = models.DateTimeField(_("demandé le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifié le"), auto_now=True)

    class Meta:
        verbose_name = _("devis")
        verbose_name_plural = _("devis")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                name="quotation_sent_is_priced",
                condition=models.Q(status="requested")
                | models.Q(status="cancelled")
                | (models.Q(total_xof__isnull=False) & models.Q(expires_at__isnull=False)),
            ),
            models.CheckConstraint(
                name="quotation_accepted_has_order",
                condition=~models.Q(status="accepted") | models.Q(order__isnull=False),
            ),
        ]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = "DV-" + secrets.token_hex(4).upper()
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return (
            self.status == self.Status.SENT
            and self.expires_at is not None
            and self.expires_at <= timezone.now()
        )


class QuotationLine(models.Model):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(
        "catalog.Product", verbose_name=_("produit"), on_delete=models.PROTECT, related_name="quotation_lines"
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        verbose_name=_("variante"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quotation_lines",
    )
    product_name = models.CharField(_("produit (copie)"), max_length=255)
    variant_label = models.CharField(_("variante (copie)"), max_length=120, blank=True)
    quantity = models.PositiveIntegerField(_("quantité"), validators=[MinValueValidator(1)])
    # Figés à l'envoi du devis (RG-DEV-03) : ni un nouveau taux ni un recalcul ne les changent.
    unit_price_xof = models.PositiveIntegerField(_("prix unitaire (FCFA)"), null=True, blank=True)
    pricing_detail = models.JSONField(_("détail du calcul"), default=dict, blank=True, editable=False)

    class Meta:
        verbose_name = _("ligne de devis")
        verbose_name_plural = _("lignes de devis")
        ordering = ["pk"]

    def __str__(self):
        return f"{self.quantity} × {self.product_name}"

    @property
    def line_total_xof(self):
        return None if self.unit_price_xof is None else self.unit_price_xof * self.quantity
