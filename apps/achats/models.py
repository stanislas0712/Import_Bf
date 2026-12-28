"""Missions d'achat en Chine (cahier v2, § 6) : un objet distinct de la commande client.

Cinq clients peuvent commander le même produit, acheté en une seule mission ; une commande
peut dépendre de plusieurs missions. Le lien se fait par quantité (MissionAllocation) :
la quantité affectée ne dépasse jamais la quantité commandée.

    Brouillon → Envoyée → Acceptée → Achat confirmé → En préparation → Remise au transporteur
    → Clôturée ; exceptions : Refusée (par le fournisseur), Annulée (par l'entreprise).

Une mission ne porte aucune donnée client (RG-MIS-01) : le fournisseur voit des produits,
des quantités, un prix d'achat de référence, des instructions et une date limite.
"""

import secrets

from django.conf import settings
from django.core.files.storage import storages
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _


def private_storage():
    """Preuves d'achat : documents internes, jamais publics (URL signée ou vue contrôlée)."""
    return storages["private"]


class PurchaseMission(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", _("Brouillon")
        SENT = "sent", _("Envoyée")
        ACCEPTED = "accepted", _("Acceptée")
        PURCHASED = "purchased", _("Achat confirmé")
        PREPARING = "preparing", _("En préparation")
        HANDED_OVER = "handed_over", _("Remise au transporteur")
        CLOSED = "closed", _("Clôturée")
        REFUSED = "refused", _("Refusée")
        CANCELLED = "cancelled", _("Annulée")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    supplier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("fournisseur"),
        on_delete=models.PROTECT,
        related_name="purchase_missions",
    )
    batch = models.ForeignKey(
        "orders.SalesBatch",
        verbose_name=_("lot de vente"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="missions",
    )
    status = models.CharField(
        _("statut"), max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    instructions = models.TextField(_("instructions"), blank=True)
    deadline = models.DateField(_("date limite d’achat"), null=True, blank=True)
    reason = models.CharField(_("motif (refus ou annulation)"), max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("créée par"), on_delete=models.PROTECT, related_name="+"
    )
    sent_at = models.DateTimeField(_("envoyée le"), null=True, blank=True)
    purchased_at = models.DateTimeField(_("achat confirmé le"), null=True, blank=True)
    created_at = models.DateTimeField(_("créée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("mission d’achat")
        verbose_name_plural = _("missions d’achat")
        ordering = ["-created_at"]
        permissions = [("peut_valider_prix", _("Peut accepter un prix d’achat au-delà de la tolérance"))]
        constraints = [
            models.CheckConstraint(
                name="mission_envoyee_a_une_date_limite",
                condition=Q(status__in=["draft", "cancelled"]) | Q(deadline__isnull=False),
            ),
        ]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = "MA-" + secrets.token_hex(4).upper()
        super().save(*args, **kwargs)

    @property
    def is_active(self) -> bool:
        """Une mission refusée ou annulée ne retient plus les quantités des commandes."""
        return self.status not in (self.Status.REFUSED, self.Status.CANCELLED)


class MissionLine(models.Model):
    """Ce que le fournisseur doit acheter : une variante, une quantité, un prix de référence."""

    class PriceReview(models.TextChoices):
        NONE = "", _("—")
        PENDING = "pending", _("À valider par l’entreprise")
        APPROVED = "approved", _("Accepté")
        REFUSED = "refused", _("Refusé")

    mission = models.ForeignKey(PurchaseMission, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="mission_lines")
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="mission_lines",
    )
    # Libellés dans la langue du fournisseur (noms d'origine, jamais ceux de la vitrine).
    product_label = models.CharField(_("produit"), max_length=255)
    variant_label = models.CharField(_("variante"), max_length=120, blank=True)
    quantity = models.PositiveIntegerField(_("quantité à acheter"), validators=[MinValueValidator(1)])
    reference_price_cny = models.DecimalField(
        _("prix d’achat de référence (CNY)"), max_digits=10, decimal_places=2
    )
    real_price_cny = models.DecimalField(
        _("prix d’achat réel (CNY)"), max_digits=10, decimal_places=2, null=True, blank=True
    )
    price_review = models.CharField(
        _("prix réel"), max_length=10, choices=PriceReview.choices, default=PriceReview.NONE, blank=True
    )
    price_note = models.CharField(_("note sur le prix"), max_length=255, blank=True)
    quantity_purchased = models.PositiveIntegerField(_("quantité achetée"), null=True, blank=True)

    class Meta:
        verbose_name = _("ligne de mission")
        verbose_name_plural = _("lignes de mission")
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                name="ligne_achat_pas_plus_que_demande",
                condition=Q(quantity_purchased__isnull=True) | Q(quantity_purchased__lte=F("quantity")),
            ),
            models.CheckConstraint(
                name="ligne_prix_reference_positif", condition=Q(reference_price_cny__gt=0)
            ),
        ]

    def __str__(self):
        return f"{self.quantity} × {self.product_label}"

    @property
    def missing(self) -> int:
        return 0 if self.quantity_purchased is None else self.quantity - self.quantity_purchased


class MissionAllocation(models.Model):
    """Part d'une ligne de commande servie par une ligne de mission (en quantité)."""

    mission_line = models.ForeignKey(MissionLine, on_delete=models.CASCADE, related_name="allocations")
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT, related_name="allocations")
    quantity = models.PositiveIntegerField(_("quantité"), validators=[MinValueValidator(1)])

    class Meta:
        verbose_name = _("affectation")
        verbose_name_plural = _("affectations")
        constraints = [
            models.UniqueConstraint(fields=["mission_line", "order_item"], name="affectation_unique"),
            models.CheckConstraint(name="affectation_quantite_positive", condition=Q(quantity__gt=0)),
        ]

    def __str__(self):
        return f"{self.quantity} pour la ligne {self.order_item_id}"


class PurchaseProof(models.Model):
    """Preuve d'achat (RG-MIS-03) : facture ou reçu, et photos ou vidéos réelles."""

    class Kind(models.TextChoices):
        INVOICE = "invoice", _("Facture ou reçu")
        PHOTO = "photo", _("Photo")
        VIDEO = "video", _("Vidéo")

    EXTENSIONS = {
        Kind.INVOICE: ["pdf", "jpg", "jpeg", "png", "webp"],
        Kind.PHOTO: ["jpg", "jpeg", "png", "webp"],
        Kind.VIDEO: ["mp4", "mov", "webm"],
    }

    mission = models.ForeignKey(PurchaseMission, on_delete=models.CASCADE, related_name="proofs")
    kind = models.CharField(_("type"), max_length=10, choices=Kind.choices)
    file = models.FileField(
        _("fichier"),
        upload_to="missions/%Y/%m/",
        storage=private_storage,
        validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp", "mp4", "mov", "webm"])],
    )
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("ajoutée le"), auto_now_add=True)

    class Meta:
        verbose_name = _("preuve d’achat")
        verbose_name_plural = _("preuves d’achat")
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} – {self.mission}"


class MissionEvent(models.Model):
    """Historique des statuts : date, utilisateur, commentaire (RG-CMD-06)."""

    mission = models.ForeignKey(PurchaseMission, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=12, choices=PurchaseMission.Status.choices, blank=True)
    to_status = models.CharField(max_length=12, choices=PurchaseMission.Status.choices)
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("étape de mission")
        verbose_name_plural = _("étapes de mission")
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.mission} → {self.get_to_status_display()}"


class StockoutCase(models.Model):
    """Dossier de rupture (RG-MIS-04) : la part d'une ligne de commande que l'achat n'a pas couverte.

    Ce n'est pas un statut de commande : le dossier avance à part. Son règlement (remboursement
    de la ligne ou avoir, au choix du client) est traité au lot 8.
    """

    class Status(models.TextChoices):
        OPEN = "open", _("Ouvert")
        RESOLVED = "resolved", _("Réglé")

    class Choice(models.TextChoices):
        REFUND = "refund", _("Remboursement")
        CREDIT = "credit", _("Avoir")

    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT, related_name="stockouts")
    mission_line = models.ForeignKey(MissionLine, on_delete=models.PROTECT, related_name="stockouts")
    quantity = models.PositiveIntegerField(_("quantité manquante"), validators=[MinValueValidator(1)])
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    note = models.CharField(_("note"), max_length=255, blank=True)
    # RG-REM-02 : le client choisit remboursement ou avoir ; ce choix vaut accord pour l'avoir.
    choice = models.CharField(_("choix du client"), max_length=10, choices=Choice.choices, blank=True)
    chosen_at = models.DateTimeField(_("choisi le"), null=True, blank=True)
    operation = models.ForeignKey(
        "payments.ManualOperation",
        verbose_name=_("remboursement"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stockouts",
    )
    created_at = models.DateTimeField(_("ouvert le"), auto_now_add=True)
    resolved_at = models.DateTimeField(_("réglé le"), null=True, blank=True)

    class Meta:
        verbose_name = _("dossier de rupture")
        verbose_name_plural = _("dossiers de rupture")
        ordering = ["-created_at"]
        constraints = [models.CheckConstraint(name="rupture_quantite_positive", condition=Q(quantity__gt=0))]

    def __str__(self):
        return f"Rupture de {self.quantity} – ligne {self.order_item_id}"

    @property
    def amount_xof(self) -> int:
        """Montant payé pour la part manquante (prix unitaire figé à la commande)."""
        return self.order_item.unit_price_xof * self.quantity
