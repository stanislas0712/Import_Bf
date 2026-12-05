from django.apps import AppConfig


class SupplierConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.fournisseuse"
    # Nom interne gardé en anglais : tables (supplier_…), migrations et URL de l'admin inchangées.
    label = "supplier"
    verbose_name = "Espace fournisseuse"
