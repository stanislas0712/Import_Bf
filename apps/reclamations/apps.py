from django.apps import AppConfig


class ClaimsConfig(AppConfig):
    """Réclamations par ligne de commande, avec preuve et décision (cahier v2, § 3 et § 7)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.reclamations"
    label = "claims"
    verbose_name = "Réclamations"
