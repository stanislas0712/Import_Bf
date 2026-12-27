"""Propositions du fournisseur et confirmations de disponibilité (cahier v2, § 4).

Une proposition est la saisie du fournisseur : elle reste séparée de la fiche produit,
que l'entreprise crée à partir d'elle sans ressaisie (services.accept_proposal). Ce que le
fournisseur change ensuite (prix d'achat, stock) ne modifie jamais la fiche directement :
cela passe par une confirmation de disponibilité, et un nouveau prix devient une alerte
à traiter par l'entreprise (RG-CAT-02).
"""

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.catalogue.models import Product, ProductVariant, validate_image_size


class ProductProposal(models.Model):
    class Status(models.TextChoices):
        PROPOSED = "proposed", _("Proposée")
        IN_REVIEW = "in_review", _("En révision")
        NEEDS_INFO = "needs_info", _("Complément demandé")
        REJECTED = "rejected", _("Refusée")
        ACCEPTED = "accepted", _("Fiche créée")

    supplier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("fournisseur"),
        on_delete=models.PROTECT,
        related_name="proposals",
        limit_choices_to={"role": "supplier"},
    )
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.PROPOSED, db_index=True
    )
    name = models.CharField(_("nom du produit"), max_length=255)
    description = models.TextField(_("description"), blank=True)
    price_cny = models.DecimalField(
        _("prix d’achat (CNY)"), max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    weight_kg = models.DecimalField(
        _("poids d’une unité (kg)"), max_digits=8, decimal_places=3, validators=[MinValueValidator(0)]
    )
    length_cm = models.DecimalField(_("longueur (cm)"), max_digits=7, decimal_places=1)
    width_cm = models.DecimalField(_("largeur (cm)"), max_digits=7, decimal_places=1)
    height_cm = models.DecimalField(_("hauteur (cm)"), max_digits=7, decimal_places=1)
    min_order_qty = models.PositiveIntegerField(
        _("quantité minimale"), default=1, validators=[MinValueValidator(1)]
    )
    stock = models.PositiveIntegerField(_("stock disponible"), default=0)

    review_note = models.CharField(
        _("motif"), max_length=500, blank=True, help_text=_("Complément demandé ou motif du refus.")
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("examinée par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(_("examinée le"), null=True, blank=True)
    product = models.OneToOneField(
        Product,
        verbose_name=_("fiche créée"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="proposal",
    )
    created_at = models.DateTimeField(_("créée le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("proposition de produit")
        verbose_name_plural = _("propositions de produits")
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="accepted") | Q(product__isnull=False),
                name="accepted_proposal_has_product",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def editable(self):
        """Le fournisseur peut corriger sa proposition tant que l'entreprise ne l'a pas tranchée."""
        return self.status in (self.Status.PROPOSED, self.Status.NEEDS_INFO, self.Status.REJECTED)


class ProposalVariant(models.Model):
    proposal = models.ForeignKey(ProductProposal, on_delete=models.CASCADE, related_name="variants")
    label = models.CharField(_("option (couleur, taille…)"), max_length=120)
    price_cny = models.DecimalField(
        _("prix propre (CNY)"),
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    weight_kg = models.DecimalField(
        _("poids propre (kg)"),
        max_digits=8,
        decimal_places=3,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    stock = models.PositiveIntegerField(_("stock"), default=0)

    class Meta:
        verbose_name = _("option proposée")
        verbose_name_plural = _("options proposées")
        ordering = ["pk"]

    def __str__(self):
        return self.label


def proposal_photo_path(instance, filename):
    return f"propositions/{instance.proposal_id}/{filename}"


class ProposalPhoto(models.Model):
    proposal = models.ForeignKey(ProductProposal, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(
        _("photo"),
        upload_to=proposal_photo_path,
        validators=[
            FileExtensionValidator(["jpg", "jpeg", "png", "webp"]),
            validate_image_size,
        ],
    )
    position = models.PositiveSmallIntegerField(_("ordre"), default=0)

    class Meta:
        verbose_name = _("photo proposée")
        verbose_name_plural = _("photos proposées")
        ordering = ["position", "pk"]

    def __str__(self):
        return f"{self.proposal} – photo {self.position + 1}"


class ProposalEvent(models.Model):
    """Historique d'une proposition, visible par le fournisseur."""

    proposal = models.ForeignKey(ProductProposal, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=20, choices=ProductProposal.Status.choices, blank=True)
    to_status = models.CharField(max_length=20, choices=ProductProposal.Status.choices)
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("étape de proposition")
        verbose_name_plural = _("historique des propositions")
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.proposal} : {self.from_status or '—'} → {self.to_status}"


class AvailabilityConfirmation(models.Model):
    """Disponibilité d'une variante (ou d'un produit sans variante), confirmée par le fournisseur.

    Demandée par l'entreprise (requested_by) ou envoyée d'elle-même par le fournisseur.
    Un prix d'achat différent de celui de la fiche ne change rien : il attend la décision
    de l'entreprise (price_review, RG-CAT-02).
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Demandée")
        AVAILABLE = "available", _("Disponible")
        OUT_OF_STOCK = "out_of_stock", _("Rupture")

    class PriceReview(models.TextChoices):
        NONE = "", _("Prix inchangé")
        PENDING = "pending", _("Nouveau prix à examiner")
        ACCEPTED = "accepted", _("Nouveau prix accepté")
        DISMISSED = "dismissed", _("Nouveau prix écarté")

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="confirmations")
    variant = models.ForeignKey(
        ProductVariant, on_delete=models.CASCADE, null=True, blank=True, related_name="confirmations"
    )
    supplier = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("fournisseur"), on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("demandée par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    requested_at = models.DateTimeField(_("demandée le"), auto_now_add=True)
    answered_at = models.DateTimeField(_("répondue le"), null=True, blank=True)
    stock = models.PositiveIntegerField(_("stock"), null=True, blank=True)
    price_cny = models.DecimalField(
        _("prix d’achat déclaré (CNY)"),
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    note = models.CharField(_("remarque"), max_length=255, blank=True)
    price_review = models.CharField(
        _("nouveau prix"), max_length=20, choices=PriceReview.choices, default=PriceReview.NONE, blank=True
    )
    price_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    price_reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("confirmation de disponibilité")
        verbose_name_plural = _("confirmations de disponibilité")
        ordering = ["-requested_at", "-pk"]
        constraints = [
            # Une seule demande en attente par variante (ou par produit sans variante).
            models.UniqueConstraint(
                fields=["product", "variant"],
                condition=Q(status="pending"),
                nulls_distinct=False,
                name="one_pending_confirmation",
            ),
            models.CheckConstraint(
                condition=~Q(price_review="pending") | Q(price_cny__isnull=False),
                name="price_review_has_price",
            ),
        ]

    def __str__(self):
        return f"{self.variant or self.product} – {self.get_status_display()}"
