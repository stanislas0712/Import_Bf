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


@shared_task
def expire_unpaid_orders():
    """Toutes les 15 minutes : commandes non payées dans le délai → « Expirée » (RG-PAY-04)."""
    return services.expire_unpaid_orders()
