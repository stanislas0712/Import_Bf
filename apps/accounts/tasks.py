import logging

from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)


@shared_task
def send_sms(phone: str, message: str):
    """Envoi d'un SMS. À brancher sur la passerelle SMS retenue ; en attendant, journalise.

    Le contenu (qui peut contenir un code OTP) n'est journalisé qu'en développement.
    """
    logger.info("SMS à %s : %s", phone, message if settings.DEBUG else "[contenu masqué]")
