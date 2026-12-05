import logging

from celery import shared_task

from .pricing import PricingError
from .services import reprice_products

logger = logging.getLogger(__name__)


@shared_task
def reprice_catalog():
    try:
        alerts = reprice_products()
    except PricingError as exc:
        logger.warning("Recalcul des prix impossible : %s", exc)
        return 0
    if alerts:
        logger.warning("%d produit(s) au-delà du seuil de variation de prix.", len(alerts))
    return len(alerts)
