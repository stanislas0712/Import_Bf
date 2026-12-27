"""Tâches planifiées des commandes (horaires : CELERY_BEAT_SCHEDULE)."""

from celery import shared_task

from .devis import expire_quotations


@shared_task
def expire_quotes():
    """RG-DEV-04 : les devis envoyés dont la validité est passée deviennent « Expiré »."""
    return expire_quotations()
