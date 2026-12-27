from django.apps import AppConfig


class BackupsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sauvegardes"
    label = "backups"
    verbose_name = "Sauvegardes"

    def ready(self):
        from . import checks  # noqa: F401  (contrôles au démarrage)
