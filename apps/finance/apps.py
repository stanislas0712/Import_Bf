from django.apps import AppConfig


class FinanceConfig(AppConfig):
    """Dépenses réelles, répartition, marges et rapports (cahier v2, § 5 et § 9)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.finance"
    label = "finance"
    verbose_name = "Dépenses et marges"
