from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class AuditLogLocked(Exception):
    """Le journal d'audit ne se modifie ni ne se supprime (cahier v2, § 10)."""


class AuditLog(models.Model):
    """Trace d'une action sensible : qui, quoi, quand, avant / après.

    Jamais modifiable ni supprimable : save() refuse une mise à jour, delete() refuse toujours.
    Seule exception : l'auteur d'une entrée devient vide si son compte est supprimé (SET_NULL).
    """

    class Action(models.TextChoices):
        PRICING_SETTING = "pricing_setting", _("Réglage de prix (taux, fret, paramètres)")
        REPRICE = "reprice", _("Recalcul des prix")
        PRODUCT_STATUS = "product_status", _("Statut d’un produit")
        PRODUCT_EDIT = "product_edit", _("Modification d’un produit")
        PROPOSAL = "proposal", _("Proposition d’un fournisseur")
        PURCHASE_PRICE = "purchase_price", _("Prix d’achat du fournisseur")
        ORDER_STATUS = "order_status", _("Statut d’une commande")
        QUOTATION = "quotation", _("Devis")
        MISSION = "mission", _("Mission d’achat")
        SHIPMENT = "shipment", _("Colis et expédition")
        DELIVERY = "delivery", _("Livraison")
        FINANCE = "finance", _("Dépenses et marges")
        CLAIM = "claim", _("Réclamations")
        USER_RIGHTS = "user_rights", _("Rôle ou droits d’un compte")
        GROUP_RIGHTS = "group_rights", _("Droits d’une fonction (groupe)")
        STAFF_LOGIN = "staff_login", _("Connexion de l’équipe")
        LOCKOUT = "lockout", _("Blocage après échecs de connexion")
        TWO_FACTOR = "two_factor", _("Double authentification")
        PAYMENT = "payment", _("Paiement")
        REFUND = "refund", _("Remboursement ou avoir")
        HANDOVER = "handover", _("Code de remise")

    created_at = models.DateTimeField(_("date"), auto_now_add=True, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("auteur"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    action = models.CharField(_("action"), max_length=30, choices=Action.choices, db_index=True)
    object_type = models.CharField(_("type d’objet"), max_length=60, blank=True)
    object_id = models.CharField(_("identifiant"), max_length=40, blank=True, db_index=True)
    object_repr = models.CharField(_("objet"), max_length=200, blank=True)
    changes = models.JSONField(_("avant / après"), default=dict, blank=True)
    note = models.CharField(_("note"), max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(_("adresse IP"), null=True, blank=True)

    class Meta:
        verbose_name = _("entrée du journal")
        verbose_name_plural = _("journal d’audit")
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%d/%m/%Y %H:%M} · {self.get_action_display()} · {self.object_repr}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise AuditLogLocked("Une entrée du journal d'audit ne se modifie pas.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogLocked("Une entrée du journal d'audit ne se supprime pas.")
