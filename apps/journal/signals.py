"""Événements tracés automatiquement : réglages de prix, connexions de l'équipe,
blocages, double authentification."""

from axes.signals import user_locked_out
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.forms.models import model_to_dict
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.backoffice.models import DutyRate, ExchangeRate, FreightRate, PricingSettings
from apps.comptes.confidentialite import mask_login

from .services import Action, diff, record


@receiver(post_save, sender=ExchangeRate)
@receiver(post_save, sender=FreightRate)
@receiver(post_save, sender=PricingSettings)
@receiver(post_save, sender=DutyRate)
def log_pricing_setting(sender, instance, created, **kwargs):
    if not created:
        return
    filters = {"mode": instance.mode} if sender is FreightRate else {}
    if sender is DutyRate:
        filters = {"hs_code": instance.hs_code_id}
    previous = sender.objects.filter(**filters).exclude(pk=instance.pk).order_by("-created_at", "-pk").first()
    exclude = {"id", "created_at", "created_by", "note"}

    def values(obj):
        return {k: v for k, v in model_to_dict(obj).items() if k not in exclude} if obj else {}

    record(
        Action.PRICING_SETTING,
        actor=instance.created_by,
        obj=instance,
        changes=diff(values(previous), values(instance)),
        note=instance.note,
    )


@receiver(user_logged_in)
def log_staff_login(sender, request, user, **kwargs):
    if user.is_staff or user.is_superuser:
        record(Action.STAFF_LOGIN, actor=user, obj=user, request=request)


@receiver(user_locked_out)
def log_lockout(sender, request, username, ip_address, **kwargs):
    path = getattr(request, "path", "")
    record(Action.LOCKOUT, note=f"{mask_login(username or '')} sur {path}", request=request)


@receiver(post_save, sender=TOTPDevice)
def log_device_saved(sender, instance, created, update_fields=None, **kwargs):
    if instance.confirmed and (created or (update_fields and "confirmed" in update_fields)):
        record(Action.TWO_FACTOR, actor=instance.user, obj=instance.user, note="Application associée")


@receiver(post_delete, sender=TOTPDevice)
def log_device_deleted(sender, instance, **kwargs):
    if instance.confirmed:
        record(Action.TWO_FACTOR, obj=instance.user, note="Application supprimée")
