from django.apps import AppConfig


class CatalogConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.catalogue"
    # Nom interne gardé en anglais : tables (catalog_…), migrations et URL de l'admin inchangées.
    label = "catalog"
    verbose_name = "Catalogue"

    def ready(self):
        from . import signals  # noqa: F401
