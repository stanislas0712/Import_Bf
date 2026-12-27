"""Alertes de paiement : une ligne au tableau de bord de l'agence et une erreur journalisée
(remontée par Sentry quand il est configuré)."""

import logging
from datetime import timedelta

from django.utils import timezone

from .models import PaymentAlert

logger = logging.getLogger("apps.paiements.alertes")
Kind = PaymentAlert.Kind


def raise_alert(kind, message: str, *, payment=None, dedupe=False):
    """Crée une alerte. dedupe : pas de doublon tant qu'une alerte du même type, ouverte depuis
    moins d'une heure, n'est pas résolue (pics de notifications invalides, agrégateur en panne)."""
    if dedupe:
        recent = timezone.now() - timedelta(hours=1)
        if PaymentAlert.objects.filter(kind=kind, resolved_at__isnull=True, created_at__gte=recent).exists():
            return None
    from apps.notifications import services as notifications

    logger.error("Alerte paiement (%s) : %s", kind, message)
    alert = PaymentAlert.objects.create(kind=kind, message=message[:255], payment=payment)
    notifications.payment_alert_to_team(alert)
    return alert


def open_alerts():
    return PaymentAlert.objects.filter(resolved_at__isnull=True).select_related("payment", "payment__order")
