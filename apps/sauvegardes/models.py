from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class BackupRun(models.Model):
    """Trace d'une opération de sauvegarde : ce qui a été fait, quand, avec quel résultat.

    Une sauvegarde n'est réputée fiable qu'une fois sa restauration testée (`VERIFY`).
    """

    class Kind(models.TextChoices):
        DATABASE = "database", _("Base de données")
        DOCUMENTS = "documents", _("Documents")
        VERIFY = "verify", _("Test de restauration")
        PRUNE = "prune", _("Rotation des copies")

    class Status(models.TextChoices):
        RUNNING = "running", _("En cours")
        SUCCESS = "success", _("Réussie")
        FAILED = "failed", _("Échouée")

    kind = models.CharField(_("type"), max_length=10, choices=Kind.choices, db_index=True)
    status = models.CharField(_("statut"), max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(_("début"), default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(_("fin"), null=True, blank=True)
    name = models.CharField(_("fichier"), max_length=255, blank=True)
    size_bytes = models.BigIntegerField(_("taille (octets)"), null=True, blank=True)
    sha256 = models.CharField(_("empreinte SHA-256"), max_length=64, blank=True)
    details = models.JSONField(_("détails"), default=dict, blank=True)
    error = models.TextField(_("erreur"), blank=True)

    class Meta:
        verbose_name = _("opération de sauvegarde")
        verbose_name_plural = _("opérations de sauvegarde")
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.get_kind_display()} du {timezone.localtime(self.started_at):%d/%m/%Y %H:%M}"

    @property
    def duration(self):
        return self.finished_at - self.started_at if self.finished_at else None
