import logging

from celery import shared_task
from django.conf import settings

from .confidentialite import mask_phone, purge_expired_otps

logger = logging.getLogger(__name__)


@shared_task
def send_sms(phone: str, message: str):
    """Envoi d'un SMS. À brancher sur la passerelle SMS retenue ; en attendant, journalise.

    Le numéro est toujours masqué dans le journal ; le contenu (qui peut contenir un
    code) n'y apparaît qu'en développement local.
    """
    logger.info("SMS à %s : %s", mask_phone(phone), message if settings.OTP_SHOW_CODE else "[contenu masqué]")


@shared_task
def purge_otps():
    """Tâche quotidienne : supprime les codes SMS de plus de 24 h."""
    deleted = purge_expired_otps()
    logger.info("Codes SMS supprimés : %d", deleted)
    return deleted
