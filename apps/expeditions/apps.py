from django.apps import AppConfig


class ExpeditionsConfig(AppConfig):
    """Colis, expéditions, douane, réception et livraisons (cahier v2, § 6 et § 9)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.expeditions"
    label = "shipments"
    verbose_name = "Expéditions et livraisons"
