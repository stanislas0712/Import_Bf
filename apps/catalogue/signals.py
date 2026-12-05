"""Un nouveau taux, tarif de fret ou paramètre de prix recalcule le catalogue."""

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.backoffice.models import ExchangeRate, FreightRate, PricingSettings

from .tasks import reprice_catalog


@receiver(post_save, sender=ExchangeRate)
@receiver(post_save, sender=FreightRate)
@receiver(post_save, sender=PricingSettings)
def schedule_reprice(sender, instance, created, **kwargs):
    if created:
        transaction.on_commit(reprice_catalog.delay)
