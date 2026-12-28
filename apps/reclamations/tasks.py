from celery import shared_task

from . import services


@shared_task
def complete_delivered_orders():
    """RG-CMD-05 : commandes livrées sans réclamation dans le délai → « Terminée »."""
    return services.complete_delivered_orders()
