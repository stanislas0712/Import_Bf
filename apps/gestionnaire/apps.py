from django.apps import AppConfig


class ManagerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.gestionnaire"
    # Libellé interne en anglais ; l'application n'a pas de modèle, donc ni table ni migration.
    label = "manager"
    verbose_name = "Espace gestionnaire"
