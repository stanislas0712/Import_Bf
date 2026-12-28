"""Paramètres du calcul de prix, réglés dans le back-office.

Chaque modèle est *versionné* : on ne modifie jamais une ligne, on en ajoute une
nouvelle. La ligne la plus récente est celle en vigueur. On garde ainsi
l'historique complet des taux et des marges (journal d'audit) et on peut savoir
avec quels paramètres un prix a été calculé.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Mod
from django.db.models.lookups import Exact
from django.utils.translation import gettext_lazy as _

RATE_VALIDATORS = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("5"))]
# Taux prélevé sur un prix (encaissement) : strictement inférieur à 100 %.
FEE_VALIDATORS = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("0.5"))]


def validate_multiple_of_5(value):
    if value % 5:
        raise ValidationError(_("Indiquez un multiple de 5 FCFA."))


class FreightMode(models.TextChoices):
    AIR = "air", _("Aérien")
    SEA = "sea", _("Maritime")


class VersionedSetting(models.Model):
    created_at = models.DateTimeField(_("en vigueur depuis"), auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("saisi par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    note = models.CharField(_("motif du changement"), max_length=255, blank=True)

    class Meta:
        abstract = True
        ordering = ["-created_at", "-pk"]
        get_latest_by = ["created_at", "pk"]

    @classmethod
    def current(cls, **filters):
        """La version en vigueur, ou None si rien n'a encore été saisi."""
        return cls.objects.filter(**filters).order_by("-created_at", "-pk").first()


class ExchangeRate(VersionedSetting):
    """T : combien de FCFA pour 1 yuan."""

    cny_to_xof = models.DecimalField(
        _("1 CNY en FCFA"),
        max_digits=10,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    source = models.CharField(_("source"), max_length=100, blank=True, help_text=_("ex. BCEAO, API, manuel"))

    class Meta(VersionedSetting.Meta):
        verbose_name = _("taux de change")
        verbose_name_plural = _("taux de change")

    def __str__(self):
        return f"1 CNY = {self.cny_to_xof} FCFA ({self.created_at:%d/%m/%Y})"


class FreightRate(VersionedSetting):
    """F : tarif de fret Chine → Ouagadougou, par mode de transport."""

    mode = models.CharField(_("mode"), max_length=10, choices=FreightMode.choices)
    price_per_kg_xof = models.PositiveIntegerField(
        _("prix au kg (FCFA)"), default=0, help_text=_("Utilisé pour l’aérien.")
    )
    price_per_cbm_xof = models.PositiveIntegerField(
        _("prix au m³ (FCFA)"), default=0, help_text=_("Utilisé pour le maritime.")
    )
    volumetric_divisor = models.PositiveIntegerField(
        _("diviseur volumétrique"),
        default=6000,
        help_text=_("Aérien : poids volumétrique (kg) = L × l × h (cm) / diviseur."),
    )
    transit_days_min = models.PositiveSmallIntegerField(_("transit min (jours)"))
    transit_days_max = models.PositiveSmallIntegerField(_("transit max (jours)"))

    class Meta(VersionedSetting.Meta):
        verbose_name = _("tarif de fret")
        verbose_name_plural = _("tarifs de fret")

    def __str__(self):
        return f"{self.get_mode_display()} ({self.created_at:%d/%m/%Y})"


class PricingSettings(VersionedSetting):
    """Paramètres du calcul poste par poste (cahier v2, § 5) et règles d'affichage du prix.

    Les droits et taxes viennent du taux daté du code SH de la fiche (DutyRate) ; `customs_rate`
    ne sert qu'aux fiches sans code SH, dont le prix n'est pas définitif (RG-PRX-05).
    """

    supplier_commission = models.DecimalField(
        _("c · commission fournisseuse"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_("En fraction : 0,05 = 5 %"),
    )
    transfer_fee = models.DecimalField(
        _("t · frais de transfert vers la Chine"), max_digits=5, decimal_places=4, validators=RATE_VALIDATORS
    )
    customs_rate = models.DecimalField(
        _("d · droits et taxes sans code SH"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_(
            "Estimation pour une fiche sans code SH (une catégorie peut avoir la sienne) ; "
            "une telle fiche ne peut pas être publiée."
        ),
    )
    margin_rate = models.DecimalField(
        _("m · marge de l’agence"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_("Taux par défaut ; une catégorie peut avoir le sien. Inclure une marge de sécurité."),
    )
    default_freight_mode = models.CharField(
        _("mode de fret par défaut"), max_length=10, choices=FreightMode.choices, default=FreightMode.AIR
    )
    rounding_step_xof = models.PositiveIntegerField(
        _("arrondi du prix (FCFA)"),
        default=50,
        validators=[MinValueValidator(5), validate_multiple_of_5],
        help_text=_(
            "Le prix est arrondi au multiple supérieur. Multiple de 5 : les agrégateurs de paiement "
            "n'acceptent que ces montants, le total payé est ainsi exactement le total affiché."
        ),
    )
    price_alert_threshold = models.DecimalField(
        _("seuil d’alerte de variation"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.05"),
        validators=RATE_VALIDATORS,
        help_text=_("Un produit recalculé dont le prix varie de plus de ce taux est signalé."),
    )
    processing_days = models.PositiveSmallIntegerField(
        _("délai d’achat en Chine (jours)"),
        default=5,
        help_text=_("Ajouté au transit pour le délai d’arrivée estimé."),
    )
    exchange_safety_rate = models.DecimalField(
        _("marge de sécurité de change"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0"),
        validators=RATE_VALIDATORS,
        help_text=_("Appliquée au taux pour la marchandise et le transport en Chine : 0,03 = 3 %."),
    )
    china_transport_cny = models.DecimalField(
        _("transport intérieur en Chine (CNY par unité)"),
        max_digits=8,
        decimal_places=2,
        default=Decimal("0"),
        validators=[MinValueValidator(0)],
        help_text=_("Par défaut ; une fiche peut avoir le sien."),
    )
    insurance_rate = models.DecimalField(
        _("assurance"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0"),
        validators=RATE_VALIDATORS,
        help_text=_("Sur la marchandise."),
    )
    transit_share_xof = models.DecimalField(
        _("transit, manutention, stockage (FCFA par unité)"),
        max_digits=10,
        decimal_places=2,
        default=Decimal("0"),
        validators=[MinValueValidator(0)],
        help_text=_("Quote-part prévue du lot."),
    )
    collection_fee_rate = models.DecimalField(
        _("frais d’encaissement"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0"),
        validators=FEE_VALIDATORS,
        help_text=_("Commission de l’agrégateur, prélevée sur le prix final : 0,025 = 2,5 %."),
    )
    quote_validity_hours = models.PositiveSmallIntegerField(
        _("validité d’un devis (heures)"),
        default=24,
        validators=[MinValueValidator(1)],
        help_text=_("RG-DEV-03 et RG-DEV-06."),
    )
    order_payment_hours = models.PositiveSmallIntegerField(
        _("délai de paiement d’une commande (heures)"),
        default=24,
        validators=[MinValueValidator(1)],
        help_text=_(
            "Au-delà, la commande non payée expire ; un paiement reçu ensuite devient un avoir (RG-PAY-04)."
        ),
    )
    mission_price_tolerance = models.DecimalField(
        _("tolérance sur le prix d’achat réel"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.03"),
        validators=RATE_VALIDATORS,
        help_text=_("Au-delà, le fournisseur attend l’accord de l’entreprise avant d’acheter (RG-MIS-02)."),
    )
    availability_days = models.PositiveSmallIntegerField(
        _("validité d’une confirmation de disponibilité (jours)"),
        default=7,
        validators=[MinValueValidator(1)],
        help_text=_("Au-delà, la variante doit être reconfirmée par le fournisseur (RG-DEV-01, RG-DEV-06)."),
    )

    claim_days = models.PositiveSmallIntegerField(
        _("délai de réclamation après la remise (jours)"),
        default=7,
        validators=[MinValueValidator(1)],
        help_text=_("Sans réclamation dans ce délai, la commande livrée passe à « Terminée » (RG-CMD-05)."),
    )

    class Meta(VersionedSetting.Meta):
        verbose_name = _("paramètres de prix")
        verbose_name_plural = _("paramètres de prix")

    def __str__(self):
        return f"Paramètres du {self.created_at:%d/%m/%Y %H:%M}"


class ExchangeRateQuote(models.Model):
    """Taux du marché trouvé automatiquement sur Internet : une *proposition*.

    Il ne change aucun prix tant que l'agence ne l'a pas appliqué (il devient
    alors un ExchangeRate, le taux en vigueur).
    """

    fetched_at = models.DateTimeField(_("relevé le"), auto_now_add=True, db_index=True)
    cny_to_xof = models.DecimalField(_("1 CNY en FCFA"), max_digits=10, decimal_places=4)
    eur_to_cny = models.DecimalField(_("1 EUR en CNY"), max_digits=10, decimal_places=4)
    source = models.CharField(_("source"), max_length=100)
    market_date = models.DateField(_("date du cours"), null=True, blank=True)

    class Meta:
        verbose_name = _("taux du marché")
        verbose_name_plural = _("taux du marché")
        ordering = ["-fetched_at", "-pk"]

    def __str__(self):
        return f"1 CNY = {self.cny_to_xof} FCFA ({self.source})"

    @classmethod
    def latest(cls):
        return cls.objects.order_by("-fetched_at", "-pk").first()


class HSCode(models.Model):
    """Code du système harmonisé (douane). Son taux est daté : DutyRate."""

    code = models.CharField(
        _("code SH"),
        max_length=12,
        unique=True,
        validators=[RegexValidator(r"^\d{4,10}$", _("De 4 à 10 chiffres, sans point ni espace."))],
    )
    label = models.CharField(_("désignation"), max_length=255)
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True)

    class Meta:
        verbose_name = _("code SH")
        verbose_name_plural = _("codes SH")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} – {self.label}"


class DutyRate(VersionedSetting):
    """Droits et taxes d'un code SH, en fraction de la valeur en douane (RG-PRX-01 : daté).

    Saisi d'après le transitaire ; jamais déduit par la plateforme.
    """

    hs_code = models.ForeignKey(
        HSCode, verbose_name=_("code SH"), on_delete=models.PROTECT, related_name="duty_rates"
    )
    rate = models.DecimalField(
        _("droits et taxes"), max_digits=5, decimal_places=4, validators=RATE_VALIDATORS
    )
    source = models.CharField(
        _("source"), max_length=100, blank=True, help_text=_("ex. transitaire, tarif douanier")
    )

    class Meta(VersionedSetting.Meta):
        verbose_name = _("taux de douane")
        verbose_name_plural = _("taux de douane")

    def __str__(self):
        return f"{self.hs_code.code} : {self.rate} ({self.created_at:%d/%m/%Y})"


class DeliveryZone(models.Model):
    """Zone de livraison locale et ses frais (cahier v2, RG-PRX-07).

    Le prix affiché s'entend retrait à l'agence compris ; la livraison s'ajoute avant le
    paiement, selon la zone. Les frais sont copiés dans la commande (ou le devis envoyé) :
    les changer ne modifie aucun montant déjà figé.
    """

    name = models.CharField(_("zone"), max_length=80, unique=True)
    fee_xof = models.PositiveIntegerField(
        _("frais de livraison (FCFA)"),
        validators=[validate_multiple_of_5],
        help_text=_("Multiple de 5 : le total payé est ainsi exactement le total affiché."),
    )
    is_active = models.BooleanField(_("proposée aux clients"), default=True)
    position = models.PositiveSmallIntegerField(_("ordre d’affichage"), default=0)
    updated_at = models.DateTimeField(_("modifiée le"), auto_now=True)

    class Meta:
        verbose_name = _("zone de livraison")
        verbose_name_plural = _("zones de livraison")
        ordering = ["position", "name"]
        constraints = [
            models.CheckConstraint(condition=Exact(Mod("fee_xof", 5), 0), name="zone_frais_multiple_de_5"),
        ]

    def __str__(self):
        return self.name
