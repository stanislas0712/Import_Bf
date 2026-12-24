from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.paiements"
    # Nom interne gardé en anglais : tables (payments_…), migrations et URL de l'admin inchangées.
    label = "payments"

    def ready(self):
        from . import checks  # noqa: F401  (enregistre les contrôles au démarrage)
