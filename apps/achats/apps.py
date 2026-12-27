from django.apps import AppConfig


class AchatsConfig(AppConfig):
    """Missions d'achat en Chine, séparées des commandes (cahier v2, § 6)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.achats"
    label = "purchase_missions"
    verbose_name = "Missions d’achat"
