"""Contrôles au démarrage : en production, une configuration de paiement dangereuse
empêche le site de démarrer (manage.py check, migrate, gunicorn via le check de déploiement)."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, register


@register()
def payment_settings(app_configs, **kwargs):
    if not getattr(settings, "IS_PRODUCTION", False):
        return []
    errors = []

    def fail(code, message, hint=""):
        errors.append(Error(message, hint=hint or None, id=f"paiements.E{code:03d}"))

    if settings.DEBUG:
        fail(1, "DEBUG est activé en production.")
    if settings.PAYMENT_PROVIDER == "simulated":
        fail(2, "L’agrégateur simulé est interdit en production.", "PAYMENT_PROVIDER=cinetpay")
    if getattr(settings, "PAYMENT_ALLOW_SIMULATED", False):
        fail(3, "PAYMENT_ALLOW_SIMULATED est interdit en production.")
    if urlsplit(settings.SITE_URL).scheme != "https":
        fail(4, "SITE_URL doit être une adresse https en production.", "ex. https://importfaso.bf")
    if settings.PAYMENT_PROVIDER == "cinetpay":
        missing = [
            name
            for name in ("CINETPAY_API_KEY", "CINETPAY_SITE_ID", "CINETPAY_SECRET_KEY")
            if not getattr(settings, name, "")
        ]
        if missing:
            fail(5, f"Clés CinetPay manquantes : {', '.join(missing)}.")
        if getattr(settings, "CINETPAY_MODE", "live") != "live":
            fail(6, "Clés CinetPay de test en production.", "CINETPAY_MODE=live avec les clés réelles")
        if urlsplit(settings.CINETPAY_BASE_URL).scheme != "https":
            fail(7, "CINETPAY_BASE_URL doit être en https.")
    return errors
