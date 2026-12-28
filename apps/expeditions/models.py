"""Colis, expéditions, douane, réception et livraisons (cahier v2, § 6 et § 9).

- Un colis (Parcel) contient des quantités de lignes de mission (ParcelItem) : on ne met
  jamais en colis plus que la quantité achetée.
- Une expédition (Shipment) regroupe des colis de plusieurs commandes, par avion ou par bateau.
- À la réception, le contenu de chaque colis reçu est affecté aux lignes de commande
  (ReceivedAllocation), en servant d'abord les commandes payées les premières (RG-EXP-03).
- Une commande peut être remise en plusieurs livraisons (Delivery), chacune confirmée par
  son propre code à 6 chiffres (RG-LIV-01).
"""

import secrets

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.achats.models import private_storage
from apps.backoffice.models import FreightMode

MAX_CODE_ATTEMPTS = 5


def _number(prefix):
    return f"{prefix}-{secrets.token_hex(4).upper()}"


class Shipment(models.Model):
    class Status(models.TextChoices):
        BUILDING = "building", _("En constitution")
        SHIPPED = "shipped", _("Expédiée")
        IN_TRANSIT = "in_transit", _("En transit")
        ARRIVED = "arrived", _("Arrivée au Burkina")
        IN_CUSTOMS = "in_customs", _("En dédouanement")
        CLEARED = "cleared", _("Dédouanée")
        RECEIVED = "received", _("Réceptionnée")
        BLOCKED = "blocked", _("Bloquée en douane")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    mode = models.CharField(_("transport"), max_length=10, choices=FreightMode.choices)
    carrier = models.CharField(_("transporteur"), max_length=120, blank=True)
    tracking = models.CharField(_("référence de suivi"), max_length=120, blank=True)
    status = models.CharField(
        _("statut"), max_length=12, choices=Status.choices, default=Status.BUILDING, db_index=True
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("créée par"), on_delete=models.PROTECT, related_name="+"
    )
    shipped_at = models.DateTimeField(_("expédiée le"), null=True, blank=True)
    received_at = models.DateTimeField(_("réceptionnée le"), null=True, blank=True)
    created_at = models.DateTimeField(_("créée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("expédition")
        verbose_name_plural = _("expéditions")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = _number("EX")
        super().save(*args, **kwargs)


class ShipmentEvent(models.Model):
    """Historique des statuts d'une expédition : date, utilisateur, commentaire."""

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=12, choices=Shipment.Status.choices, blank=True)
    to_status = models.CharField(max_length=12, choices=Shipment.Status.choices)
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("étape d’expédition")
        verbose_name_plural = _("étapes d’expédition")
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.shipment} → {self.get_to_status_display()}"


class CustomsDeclaration(models.Model):
    """Déclaration en douane d'une expédition : référence, droits payés, justificatif."""

    shipment = models.OneToOneField(Shipment, on_delete=models.CASCADE, related_name="customs")
    reference = models.CharField(_("référence de la déclaration"), max_length=80)
    duties_xof = models.PositiveIntegerField(_("droits et taxes payés (FCFA)"), default=0)
    document = models.FileField(
        _("justificatif"),
        upload_to="douane/%Y/%m/",
        storage=private_storage,
        blank=True,
        validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp"])],
    )
    declared_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    declared_at = models.DateTimeField(_("déclarée le"), default=timezone.now)

    class Meta:
        verbose_name = _("déclaration en douane")
        verbose_name_plural = _("déclarations en douane")

    def __str__(self):
        return f"{self.reference} ({self.shipment})"


class Parcel(models.Model):
    """Colis (RG-EXP-01) : numéro, poids, dimensions, photos, contenu détaillé."""

    class Status(models.TextChoices):
        PACKED = "packed", _("Prêt")
        RECEIVED = "received", _("Réceptionné")
        MISSING = "missing", _("Manquant à la réception")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    supplier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("fournisseur"),
        on_delete=models.PROTECT,
        related_name="parcels",
    )
    shipment = models.ForeignKey(
        Shipment,
        verbose_name=_("expédition"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="parcels",
    )
    weight_kg = models.DecimalField(
        _("poids (kg)"), max_digits=8, decimal_places=3, validators=[MinValueValidator(0)]
    )
    length_cm = models.PositiveSmallIntegerField(_("longueur (cm)"))
    width_cm = models.PositiveSmallIntegerField(_("largeur (cm)"))
    height_cm = models.PositiveSmallIntegerField(_("hauteur (cm)"))
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.PACKED, db_index=True
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True)
    received_at = models.DateTimeField(_("réceptionné le"), null=True, blank=True)

    class Meta:
        verbose_name = _("colis")
        verbose_name_plural = _("colis")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(name="colis_poids_positif", condition=Q(weight_kg__gt=0)),
        ]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = _number("CO")
        super().save(*args, **kwargs)

    @property
    def stage(self) -> str:
        """Où en est le colis, pour le client : son statut, sinon celui de son expédition."""
        if self.status != self.Status.PACKED:
            return self.get_status_display()
        if self.shipment_id is None or self.shipment.status == Shipment.Status.BUILDING:
            return _("En préparation en Chine")
        return self.shipment.get_status_display()


class ParcelPhoto(models.Model):
    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE, related_name="photos")
    file = models.FileField(
        _("photo"),
        upload_to="colis/%Y/%m/",
        storage=private_storage,
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"])],
    )
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("photo de colis")
        verbose_name_plural = _("photos de colis")
        ordering = ["created_at"]

    def __str__(self):
        return f"Photo {self.parcel}"


class ParcelItem(models.Model):
    """Contenu d'un colis : une quantité d'une ligne de mission. Affecté aux clients à la réception."""

    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE, related_name="items")
    mission_line = models.ForeignKey(
        "purchase_missions.MissionLine", on_delete=models.PROTECT, related_name="parcel_items"
    )
    quantity = models.PositiveIntegerField(_("quantité"))

    class Meta:
        verbose_name = _("contenu de colis")
        verbose_name_plural = _("contenus de colis")
        constraints = [
            models.UniqueConstraint(fields=["parcel", "mission_line"], name="une_ligne_par_colis"),
            models.CheckConstraint(name="contenu_colis_positif", condition=Q(quantity__gt=0)),
        ]

    def __str__(self):
        return f"{self.quantity} × {self.mission_line}"


class ReceivedAllocation(models.Model):
    """Pièces reçues affectées à une ligne de commande (RG-EXP-03)."""

    parcel_item = models.ForeignKey(ParcelItem, on_delete=models.PROTECT, related_name="allocations")
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT, related_name="received")
    quantity = models.PositiveIntegerField(_("quantité"))

    class Meta:
        verbose_name = _("affectation à la réception")
        verbose_name_plural = _("affectations à la réception")
        constraints = [
            models.UniqueConstraint(fields=["parcel_item", "order_item"], name="une_affectation_par_colis"),
            models.CheckConstraint(name="affectation_reception_positive", condition=Q(quantity__gt=0)),
        ]

    def __str__(self):
        return f"{self.quantity} reçues pour la ligne {self.order_item_id}"


class Delivery(models.Model):
    """Remise au client d'une partie ou de toute la commande (retrait à l'agence ou domicile).

    Le code à 6 chiffres part par SMS à la création. Seul son haché est enregistré ; il se
    bloque après MAX_CODE_ATTEMPTS essais (RG-LIV-01).
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("En attente")
        IN_PROGRESS = "in_progress", _("En cours")
        DELIVERED = "delivered", _("Livrée")
        FAILED = "failed", _("Échec, à replanifier")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    order = models.ForeignKey(
        "orders.Order", verbose_name=_("commande"), on_delete=models.PROTECT, related_name="deliveries"
    )
    status = models.CharField(
        _("statut"), max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    note = models.CharField(_("commentaire"), max_length=255, blank=True)
    code_hash = models.CharField(max_length=128, blank=True)
    code_expires_at = models.DateTimeField(_("code valable jusqu’au"), null=True, blank=True)
    code_attempts = models.PositiveSmallIntegerField(_("essais du code"), default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    delivered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    delivered_at = models.DateTimeField(_("livrée le"), null=True, blank=True)
    created_at = models.DateTimeField(_("créée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("livraison")
        verbose_name_plural = _("livraisons")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                name="livraison_essais_plafonnes", condition=Q(code_attempts__lte=MAX_CODE_ATTEMPTS)
            ),
        ]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = _number("LV")
        super().save(*args, **kwargs)

    @property
    def code_blocked(self) -> bool:
        return self.code_attempts >= MAX_CODE_ATTEMPTS

    @property
    def code_expired(self) -> bool:
        return self.code_expires_at is None or self.code_expires_at <= timezone.now()


class DeliveryItem(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="items")
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT, related_name="delivered")
    quantity = models.PositiveIntegerField(_("quantité"))

    class Meta:
        verbose_name = _("article livré")
        verbose_name_plural = _("articles livrés")
        constraints = [
            models.UniqueConstraint(fields=["delivery", "order_item"], name="une_ligne_par_livraison"),
            models.CheckConstraint(name="article_livre_positif", condition=Q(quantity__gt=0)),
        ]

    def __str__(self):
        return f"{self.quantity} × {self.order_item}"
