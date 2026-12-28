import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum
from django.utils.translation import gettext_lazy as _


class ImmutableError(Exception):
    """Écriture comptable : jamais modifiée ni supprimée, seulement compensée."""


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ImmutableError(f"{self.model._meta.verbose_name} : modification interdite.")

    def delete(self):
        raise ImmutableError(f"{self.model._meta.verbose_name} : suppression interdite.")


class AppendOnly(models.Model):
    """Ligne ajoutée une fois, jamais modifiée ni supprimée (un déclencheur PostgreSQL le garantit
    aussi en base, même hors de Django)."""

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ImmutableError(f"{self._meta.verbose_name} : modification interdite.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableError(f"{self._meta.verbose_name} : suppression interdite.")


class Payment(models.Model):
    """Un paiement Mobile Money (paiement unique de la commande) ou un remboursement.

    Le statut ne passe à « réussi » qu'après vérification auprès de l'agrégateur
    (notification ou réconciliation), jamais sur le simple retour du navigateur.
    """

    class Kind(models.TextChoices):
        ORDER = "order", _("Paiement de la commande")
        # Ancien parcours en deux versements : gardés pour l'historique, plus jamais créés.
        DEPOSIT = "deposit", _("Acompte (ancien parcours)")
        BALANCE = "balance", _("Solde (ancien parcours)")
        REFUND = "refund", _("Remboursement")

    class Operator(models.TextChoices):
        ORANGE = "orange", _("Orange Money")
        MOOV = "moov", _("Moov Money")
        OTHER = "other", _("Autre / non précisé")

    class Status(models.TextChoices):
        INITIATED = "initiated", _("Initié")
        PENDING = "pending", _("En attente")
        SUCCEEDED = "succeeded", _("Réussi")
        FAILED = "failed", _("Échoué")
        EXPIRED = "expired", _("Expiré")
        # Somme ou devise différente de l'attendu : jamais validé automatiquement, alerte à l'agence.
        MISMATCH = "mismatch", _("Montant incohérent")
        PARTLY_REFUNDED = "partly_refunded", _("Remboursé en partie")
        REFUNDED = "refunded", _("Remboursé")

    FINAL = (
        Status.SUCCEEDED,
        Status.FAILED,
        Status.EXPIRED,
        Status.MISMATCH,
        Status.PARTLY_REFUNDED,
        Status.REFUNDED,
    )
    ACTIVE = (Status.INITIATED, Status.PENDING)

    order = models.ForeignKey(
        "orders.Order", verbose_name=_("commande"), on_delete=models.PROTECT, related_name="payments"
    )
    kind = models.CharField(_("type"), max_length=10, choices=Kind.choices)
    amount_xof = models.PositiveIntegerField(_("montant attendu (FCFA)"))
    # Ce que l'agrégateur a confirmé (interrogation de son API), jamais ce qu'a dit le navigateur.
    confirmed_amount_xof = models.PositiveIntegerField(_("montant confirmé (FCFA)"), null=True, blank=True)
    currency = models.CharField(_("devise"), max_length=3, default="XOF", editable=False)
    operator = models.CharField(
        _("opérateur"), max_length=10, choices=Operator.choices, default=Operator.OTHER
    )
    provider = models.CharField(_("agrégateur"), max_length=20)
    reference = models.CharField(_("référence interne"), max_length=40, unique=True, editable=False)
    provider_reference = models.CharField(_("référence agrégateur"), max_length=100, blank=True)
    status = models.CharField(
        _("statut"), max_length=20, choices=Status.choices, default=Status.INITIATED, db_index=True
    )
    check_count = models.PositiveSmallIntegerField(_("vérifications auprès de l’agrégateur"), default=0)
    # Page de paiement de l'agrégateur : le client qui a fermé l'onglet reprend la même tentative.
    checkout_url = models.URLField(_("page de paiement"), max_length=500, blank=True, editable=False)
    # Argent reçu mais pas affecté à l'étape (étape déjà réglée, commande annulée, paiement tardif
    # insuffisant) : il est devenu un avoir du client.
    credited = models.BooleanField(_("converti en avoir"), default=False)
    failure_reason = models.CharField(_("motif d’échec"), max_length=255, blank=True)
    # Réponse de l'agrégateur, sans clé ni donnée sensible (voir providers.sanitize).
    raw_response = models.JSONField(_("réponse de l’agrégateur"), default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("initié par"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifié le"), auto_now=True)
    paid_at = models.DateTimeField(_("payé le"), null=True, blank=True)

    class Meta:
        verbose_name = _("paiement")
        verbose_name_plural = _("paiements")
        ordering = ["-created_at"]
        permissions = [
            ("peut_rembourser", _("Peut demander un remboursement, un avoir ou un encaissement manuel")),
            # RG-ACC-04 : valider est un droit à part ; la demandeuse ne valide jamais sa demande.
            ("peut_valider_remboursement", _("Peut valider un remboursement ou un encaissement manuel")),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(amount_xof__gt=0), name="paiement_montant_positif"),
            # Un seul paiement réussi par commande et par étape (l'argent d'un second paiement
            # devient un avoir et ne compte pas pour l'étape).
            models.UniqueConstraint(
                fields=["order", "kind"],
                condition=Q(status="succeeded", credited=False) & ~Q(kind="refund"),
                name="un_paiement_reussi_par_etape",
            ),
            # Une seule tentative en cours par commande et par étape (double clic, deux onglets).
            models.UniqueConstraint(
                fields=["order", "kind"],
                condition=Q(status__in=["initiated", "pending"]),
                name="une_tentative_active_par_etape",
            ),
        ]

    def __str__(self):
        return f"{self.reference} · {self.get_kind_display()} · {self.amount_xof} FCFA"

    def save(self, *args, **kwargs):
        if not self.reference:
            # Nouvelle valeur à chaque tentative, jamais réutilisée, impossible à deviner.
            # Lettres et chiffres seulement : CinetPay refuse certains caractères spéciaux.
            self.reference = "IFP" + secrets.token_hex(8).upper()
        super().save(*args, **kwargs)

    @property
    def is_final(self):
        return self.status in self.FINAL


class Credit(AppendOnly):
    """Avoir du client : registre de mouvements (positif = accordé, négatif = utilisé).

    Le solde ne devient jamais négatif : chaque utilisation se fait sous verrou du compte
    client (services.start_payment), pour un montant au plus égal au solde.
    """

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="credits"
    )
    amount_xof = models.IntegerField(_("montant (FCFA)"))
    # Étape payée avec l'avoir (paiement de la commande) : sert à calculer le reste à payer
    # et à rendre l'avoir si le paiement échoue. Vide pour un avoir accordé.
    step = models.CharField(_("étape"), max_length=10, choices=Payment.Kind.choices, blank=True)
    reason = models.CharField(_("motif"), max_length=255)
    order = models.ForeignKey(
        "orders.Order",
        verbose_name=_("commande"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="credits",
    )
    payment = models.ForeignKey(
        Payment, verbose_name=_("paiement"), on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # PROTECT : une ligne immuable ne peut pas être mise à jour (SET_NULL) ; un compte qui a
    # écrit en comptabilité est désactivé, jamais supprimé.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("date"), auto_now_add=True)

    class Meta:
        verbose_name = _("avoir")
        verbose_name_plural = _("avoirs")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.client} · {self.amount_xof:+d} FCFA · {self.reason}"

    @classmethod
    def balance(cls, client) -> int:
        return cls.objects.filter(client=client).aggregate(total=Sum("amount_xof"))["total"] or 0


class LedgerEntry(AppendOnly):
    """Écriture comptable d'une commande : encaissement, avoir utilisé ou rendu, remboursement.

    Montant signé : positif quand l'argent est acquis à la commande, négatif quand il en sort.
    Le reste à payer d'une étape se calcule depuis ces écritures, pas depuis le statut.
    """

    class Kind(models.TextChoices):
        COLLECTION = "collection", _("Encaissement Mobile Money")
        CASH = "cash", _("Encaissement manuel")
        CREDIT_USE = "credit_use", _("Avoir utilisé")
        CREDIT_RETURN = "credit_return", _("Avoir rendu au client")
        TO_CREDIT = "to_credit", _("Converti en avoir")
        REFUND = "refund", _("Remboursement")

    order = models.ForeignKey(
        "orders.Order", verbose_name=_("commande"), on_delete=models.PROTECT, related_name="ledger"
    )
    kind = models.CharField(_("type"), max_length=20, choices=Kind.choices)
    # Étape réglée par l'écriture (paiement de la commande) ; vide si l'argent n'est affecté à aucune.
    step = models.CharField(_("étape"), max_length=10, choices=Payment.Kind.choices, blank=True)
    amount_xof = models.IntegerField(_("montant (FCFA)"))
    payment = models.ForeignKey(
        Payment, verbose_name=_("paiement"), on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    note = models.CharField(_("détail"), max_length=255, blank=True)
    # PROTECT : une ligne immuable ne peut pas être mise à jour (SET_NULL) ; un compte qui a
    # écrit en comptabilité est désactivé, jamais supprimé.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("date"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("écriture comptable")
        verbose_name_plural = _("écritures comptables")
        ordering = ["created_at", "pk"]
        constraints = [models.CheckConstraint(condition=~Q(amount_xof=0), name="ecriture_non_nulle")]

    def __str__(self):
        return f"{self.order} · {self.get_kind_display()} · {self.amount_xof:+d} FCFA"

    @classmethod
    def total(cls, order, **filters) -> int:
        return cls.objects.filter(order=order, **filters).aggregate(t=Sum("amount_xof"))["t"] or 0


class PaymentAlert(models.Model):
    """Anomalie à traiter par l'agence : affichée au tableau de bord jusqu'à sa résolution."""

    class Kind(models.TextChoices):
        MISMATCH = "mismatch", _("Montant ou devise incohérents")
        BAD_SIGNATURE = "bad_signature", _("Notifications à signature invalide")
        PROVIDER_DOWN = "provider_down", _("Agrégateur injoignable")
        RECONCILIATION = "reconciliation", _("Écart de rapprochement")
        ORDER_NOT_UPDATED = "order_not_updated", _("Paiement réussi sans changement de commande")

    kind = models.CharField(_("type"), max_length=20, choices=Kind.choices, db_index=True)
    payment = models.ForeignKey(
        Payment,
        verbose_name=_("paiement"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="alerts",
    )
    message = models.CharField(_("message"), max_length=255)
    created_at = models.DateTimeField(_("date"), auto_now_add=True, db_index=True)
    resolved_at = models.DateTimeField(_("résolue le"), null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("résolue par"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = _("alerte de paiement")
        verbose_name_plural = _("alertes de paiement")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.message}"


class ManualOperation(models.Model):
    """Remboursement ou encaissement fait à la main : demandé par une personne, exécuté
    tout de suite sous le seuil, sinon validé par une autre personne.

    La clé, générée par le formulaire, rend la demande idempotente (double clic, renvoi).
    """

    class Kind(models.TextChoices):
        REFUND = "refund", _("Remboursement")
        CASH = "cash", _("Encaissement manuel")

    class Mode(models.TextChoices):
        CREDIT = "credit", _("Avoir sur une prochaine commande")
        MOBILE_MONEY = "manual", _("Mobile Money hors plateforme")

    class Status(models.TextChoices):
        REQUESTED = "requested", _("À valider")
        DONE = "done", _("Exécutée")
        REJECTED = "rejected", _("Rejetée")

    key = models.CharField(_("clé"), max_length=64, unique=True, editable=False)
    order = models.ForeignKey(
        "orders.Order", verbose_name=_("commande"), on_delete=models.PROTECT, related_name="manual_operations"
    )
    kind = models.CharField(_("nature"), max_length=10, choices=Kind.choices)
    mode = models.CharField(_("mode"), max_length=10, choices=Mode.choices, blank=True)
    step = models.CharField(_("étape"), max_length=10, choices=Payment.Kind.choices, blank=True)
    # Ligne remboursée (rupture, réclamation) : son plafond est ce qui a été payé pour elle (RG-REM-01).
    order_item = models.ForeignKey(
        "orders.OrderItem",
        verbose_name=_("ligne"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="refunds",
    )
    amount_xof = models.PositiveIntegerField(_("montant (FCFA)"))
    reason = models.CharField(_("motif"), max_length=255)
    proof = models.CharField(_("preuve"), max_length=100, blank=True)
    status = models.CharField(_("statut"), max_length=10, choices=Status.choices, default=Status.REQUESTED)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("demandée par"), on_delete=models.PROTECT, related_name="+"
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("validée ou rejetée par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    payment = models.ForeignKey(
        Payment, verbose_name=_("paiement"), on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(_("demandée le"), auto_now_add=True)
    decided_at = models.DateTimeField(_("décidée le"), null=True, blank=True)

    class Meta:
        verbose_name = _("opération manuelle")
        verbose_name_plural = _("opérations manuelles")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_xof__gt=0), name="operation_montant_positif"),
            models.CheckConstraint(
                condition=Q(decided_by__isnull=True) | ~Q(decided_by=models.F("requested_by")),
                name="operation_validee_par_une_autre_personne",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.amount_xof} FCFA · {self.order}"
