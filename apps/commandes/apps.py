from django.apps import AppConfig


class OrdersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.commandes"
    # Nom interne gardé en anglais : tables (orders_…), migrations et URL de l'admin inchangées.
    label = "orders"
    verbose_name = "Commandes"
