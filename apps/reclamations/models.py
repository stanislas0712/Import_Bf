"""Réclamation : un dossier lié à une ligne de commande, jamais un statut de commande (§ 6).

Le client signale un article manquant, abîmé ou non conforme, avec une photo, et dit ce qu'il
souhaite. L'entreprise accepte ou refuse. Un avoir n'est accordé que si le client l'a demandé
(RG-REM-02) ; un remboursement ou un avoir passe par une opération validée par une seconde
personne (RG-ACC-04) et ne dépasse jamais ce qui a été payé pour la ligne (RG-REM-01).
"""

import secrets

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.achats.models import private_storage


class Claim(models.Model):
    class Kind(models.TextChoices):
        MISSING = "missing", _("Article manquant")
        DAMAGED = "damaged", _("Article abîmé")
        NON_CONFORMING = "non_conforming", _("Article non conforme")

    class Wish(models.TextChoices):
        REPLACEMENT = "replacement", _("Un remplacement")
        CREDIT = "credit", _("Un avoir sur une prochaine commande")
        REFUND = "refund", _("Un remboursement")

    class Status(models.TextChoices):
        OPEN = "open", _("En cours d’examen")
        ACCEPTED = "accepted", _("Acceptée")
        REJECTED = "rejected", _("Refusée")
        RESOLVED = "resolved", _("Réglée")

    OPEN_STATUSES = (Status.OPEN, Status.ACCEPTED)

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    order_item = models.ForeignKey(
        "orders.OrderItem", verbose_name=_("ligne"), on_delete=models.PROTECT, related_name="claims"
    )
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="claims"
    )
    kind = models.CharField(_("problème"), max_length=20, choices=Kind.choices)
    quantity = models.PositiveIntegerField(_("quantité concernée"), validators=[MinValueValidator(1)])
    description = models.TextField(_("description"), max_length=1000)
    wish = models.CharField(_("souhait du client"), max_length=20, choices=Wish.choices)
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    # Remède retenu par l'entreprise : jamais « avoir » si le client ne l'a pas demandé.
    remedy = models.CharField(_("solution retenue"), max_length=20, choices=Wish.choices, blank=True)
    amount_xof = models.PositiveIntegerField(_("montant (FCFA)"), null=True, blank=True)
    decision_note = models.CharField(_("réponse au client"), max_length=500, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("décidée par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    decided_at = models.DateTimeField(_("décidée le"), null=True, blank=True)
    operation = models.ForeignKey(
        "payments.ManualOperation",
        verbose_name=_("remboursement"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="claims",
    )
    created_at = models.DateTimeField(_("ouverte le"), auto_now_add=True)
    resolved_at = models.DateTimeField(_("réglée le"), null=True, blank=True)

    class Meta:
        verbose_name = _("réclamation")
        verbose_name_plural = _("réclamations")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="reclamation_quantite_positive"),
            # RG-REM-02 : un avoir n'est retenu que si le client l'a demandé.
            models.CheckConstraint(
                condition=~Q(remedy="credit") | Q(wish="credit"), name="reclamation_avoir_si_demande"
            ),
        ]

    def __str__(self):
        return f"{self.number} · {self.get_kind_display()}"

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = f"RC-{secrets.token_hex(4).upper()}"
        super().save(*args, **kwargs)

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES


class ClaimPhoto(models.Model):
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="photos")
    file = models.FileField(
        _("photo"),
        upload_to="reclamations/%Y/%m/",
        storage=private_storage,
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"])],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("photo de réclamation")
        verbose_name_plural = _("photos de réclamation")
        ordering = ["created_at"]

    def __str__(self):
        return f"Photo {self.pk} de {self.claim_id}"


class Review(models.Model):
    """Avis du client sur un article reçu : une note de 1 à 5, un commentaire facultatif.

    Un seul avis par ligne de commande ; il se donne après la remise (cahier v2, § 3, espace client).
    """

    order_item = models.OneToOneField(
        "orders.OrderItem", verbose_name=_("article"), on_delete=models.PROTECT, related_name="review"
    )
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="reviews"
    )
    rating = models.PositiveSmallIntegerField(_("note"))
    comment = models.TextField(_("commentaire"), max_length=1000, blank=True)
    created_at = models.DateTimeField(_("donné le"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("avis")
        verbose_name_plural = _("avis")
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5), name="avis_note_1_a_5"),
        ]

    def __str__(self):
        return f"{self.rating}/5 · {self.order_item_id}"
