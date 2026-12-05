from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.comptes"
    # Nom interne gardé en anglais : tables (accounts_…), migrations et URL de l'admin inchangées.
    label = "accounts"
    verbose_name = "Comptes"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from .deux_facteurs import limit_staff_session

        user_logged_in.connect(limit_staff_session, dispatch_uid="comptes_limit_staff_session")
