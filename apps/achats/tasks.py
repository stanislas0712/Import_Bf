"""Tâches planifiées des achats (horaires : CELERY_BEAT_SCHEDULE)."""

from celery import shared_task

from . import services


@shared_task
def close_due_batches():
    """Lots de vente arrivés à leur date de clôture : clôturés, l'équipe propose les missions."""
    return services.close_due_batches()
