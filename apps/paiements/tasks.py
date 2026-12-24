from celery import shared_task

from . import services


@shared_task
def reconcile_payments():
    """Toutes les 5 minutes : paiements en attente vérifiés auprès de l'agrégateur."""
    return services.reconcile()


@shared_task
def daily_payment_check():
    """Chaque nuit : paiements réussis rapprochés avec l'agrégateur, écarts en alerte."""
    return services.daily_check()
