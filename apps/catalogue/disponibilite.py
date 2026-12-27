"""Disponibilité confirmée par le fournisseur (cahier v2, § 4, RG-DEV-01 et RG-DEV-06).

Une variante confirmée depuis moins de `availability_days` jours (paramètre, 7 par défaut)
se commande et se paie directement ; au-delà, elle est « à confirmer ».
"""

from datetime import timedelta

from django.utils import timezone

DEFAULT_DAYS = 7


def valid_days() -> int:
    from apps.backoffice.models import PricingSettings

    current = PricingSettings.current()
    return current.availability_days if current else DEFAULT_DAYS


def is_recent(confirmed_at, *, days=None, now=None) -> bool:
    if confirmed_at is None:
        return False
    days = valid_days() if days is None else days
    return confirmed_at >= (now or timezone.now()) - timedelta(days=days)


def stale_before(days=None):
    """Date avant laquelle une confirmation est trop ancienne."""
    return timezone.now() - timedelta(days=valid_days() if days is None else days)
