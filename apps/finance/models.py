"""Coût réel (cahier v2, § 5 « Coûts prévus et coûts réels ») : dépenses, répartition, clôture.

Un « lot » de coûts est une mission d'achat (marchandise, commission, transfert, transport en
Chine ; RG-MIS-05 : paiement du fournisseur) ou une expédition (fret, assurance, douane,
transit). Chaque dépense se répartit sur les lignes de commande réellement servies par son lot,
selon une clé choisie ; la somme répartie est égale à la dépense, au franc près. La clôture d'un
lot fige ses dépenses et son résultat.
"""

import secrets

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.achats.models import private_storage

MAX_PROOF_BYTES = 10 * 1024 * 1024


class Expense(models.Model):
    class Kind(models.TextChoices):
        # Codes alignés sur les postes du calcul de prix (apps/catalogue/pricing.py, POSTES).
        GOODS = "goods", _("Marchandise (paiement du fournisseur)")
        COMMISSION = "commission", _("Commission du fournisseur")
        TRANSFER = "transfer", _("Transfert vers la Chine")
        CHINA_TRANSPORT = "china_transport", _("Transport intérieur en Chine")
        FREIGHT = "freight", _("Fret international")
        INSURANCE = "insurance", _("Assurance")
        DUTIES = "duties", _("Droits et taxes")
        TRANSIT = "transit", _("Transit, manutention, stockage")
        OTHER = "other", _("Autre")

    class Key(models.TextChoices):
        WEIGHT = "weight", _("Poids réel")
        VOLUMETRIC = "volumetric", _("Poids volumétrique")
        VOLUME = "volume", _("Volume")
        VALUE = "value", _("Valeur")
        MANUAL = "manual", _("Répartition manuelle")

    number = models.CharField(_("numéro"), max_length=20, unique=True, editable=False)
    mission = models.ForeignKey(
        "purchase_missions.PurchaseMission",
        verbose_name=_("mission"),
        on_delete=models.PROTECT,
        related_name="expenses",
        null=True,
        blank=True,
    )
    shipment = models.ForeignKey(
        "shipments.Shipment",
        verbose_name=_("expédition"),
        on_delete=models.PROTECT,
        related_name="expenses",
        null=True,
        blank=True,
    )
    kind = models.CharField(_("nature"), max_length=20, choices=Kind.choices)
    label = models.CharField(_("libellé"), max_length=200)
    amount_xof = models.PositiveIntegerField(_("montant (FCFA)"), validators=[MinValueValidator(1)])
    paid_on = models.DateField(_("payée le"))
    key = models.CharField(_("clé de répartition"), max_length=12, choices=Key.choices)
    proof = models.FileField(
        _("justificatif"),
        upload_to="depenses/%Y/%m/",
        storage=private_storage,
        validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp"])],
    )
    allocated_at = models.DateTimeField(_("répartie le"), null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("saisie le"), auto_now_add=True)

    class Meta:
        verbose_name = _("dépense")
        verbose_name_plural = _("dépenses")
        ordering = ["-paid_on", "-pk"]
        constraints = [
            models.CheckConstraint(name="depense_montant_positif", condition=Q(amount_xof__gt=0)),
            # Une dépense appartient à un seul lot : une mission OU une expédition.
            models.CheckConstraint(
                name="depense_un_seul_lot",
                condition=(Q(mission__isnull=False, shipment__isnull=True))
                | (Q(mission__isnull=True, shipment__isnull=False)),
            ),
        ]

    def __str__(self):
        return f"{self.number} · {self.label}"

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = f"DP-{secrets.token_hex(4).upper()}"
        super().save(*args, **kwargs)

    @property
    def lot(self):
        return self.mission or self.shipment


class ExpenseAllocation(models.Model):
    """Part d'une dépense supportée par une ligne de commande, en FCFA entiers."""

    expense = models.ForeignKey(Expense, on_delete=models.CASCADE, related_name="allocations")
    order_item = models.ForeignKey(
        "orders.OrderItem", on_delete=models.PROTECT, related_name="expense_shares"
    )
    amount_xof = models.PositiveIntegerField(_("part (FCFA)"))

    class Meta:
        verbose_name = _("part de dépense")
        verbose_name_plural = _("parts de dépense")
        constraints = [
            models.UniqueConstraint(fields=["expense", "order_item"], name="part_unique_par_ligne"),
        ]

    def __str__(self):
        return f"{self.amount_xof} FCFA · {self.order_item}"


class LotClosure(models.Model):
    """Clôture d'un lot (droit de validation) : dépenses et résultat figés."""

    mission = models.OneToOneField(
        "purchase_missions.PurchaseMission",
        on_delete=models.PROTECT,
        related_name="closure",
        null=True,
        blank=True,
    )
    shipment = models.OneToOneField(
        "shipments.Shipment", on_delete=models.PROTECT, related_name="closure", null=True, blank=True
    )
    result = models.JSONField(_("résultat figé"), default=dict)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    closed_at = models.DateTimeField(_("clôturé le"), auto_now_add=True)

    class Meta:
        verbose_name = _("clôture de lot")
        verbose_name_plural = _("clôtures de lot")
        permissions = [("peut_cloturer", "Peut clôturer un lot (dépenses et marge figées)")]
        constraints = [
            models.CheckConstraint(
                name="cloture_un_seul_lot",
                condition=(Q(mission__isnull=False, shipment__isnull=True))
                | (Q(mission__isnull=True, shipment__isnull=False)),
            ),
        ]

    def __str__(self):
        return f"Clôture {self.mission or self.shipment}"
