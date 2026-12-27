"""Contrôles au démarrage : en production, une configuration de paiement dangereuse
empêche le site de démarrer (manage.py check, migrate, gunicorn via le check de déploiement)."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error, Warning, register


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


@register()
def single_payment_amounts(app_configs, **kwargs):
    """Le total d'une commande doit être exactement le montant débité : multiple de 5 FCFA."""
    if settings.DELIVERY_FEE_XOF % 5:
        return [
            Error(
                f"DELIVERY_FEE_XOF ({settings.DELIVERY_FEE_XOF}) n’est pas un multiple de 5 FCFA.",
                hint="Les agrégateurs n’acceptent que des multiples de 5 : le total payé serait différent.",
                id="paiements.E008",
            )
        ]
    return []


@register()
def invoice_seller(app_configs, **kwargs):
    if not getattr(settings, "IS_PRODUCTION", False):
        return []
    missing = [key for key in ("name", "address", "ifu", "rccm") if not settings.INVOICE_SELLER.get(key)]
    if missing:
        return [
            Warning(
                f"Mentions légales des factures incomplètes : {', '.join(missing)}.",
                hint="INVOICE_SELLER_NAME, INVOICE_SELLER_ADDRESS, INVOICE_SELLER_IFU, INVOICE_SELLER_RCCM",
                id="paiements.W001",
            )
        ]
    return []


@register()
def team_email(app_configs, **kwargs):
    """L'agence est prévenue par e-mail de chaque commande payée et de chaque anomalie."""
    if not getattr(settings, "IS_PRODUCTION", False) or settings.EMAIL_HOST:
        return []
    return [
        Warning(
            "Aucun serveur d’e-mail : l’agence ne sera pas prévenue des commandes payées.",
            hint="EMAIL_HOST, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, DEFAULT_FROM_EMAIL",
            id="paiements.W002",
        )
    ]
