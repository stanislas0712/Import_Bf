from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.comptes"
    # Nom interne gardé en anglais : tables (accounts_…), migrations et URL de l'admin inchangées.
    label = "accounts"
    verbose_name = "Comptes"
