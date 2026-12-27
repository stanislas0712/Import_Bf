"""Écriture dans le journal d'audit."""

import ipaddress
import logging

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from .models import AuditLog

logger = logging.getLogger(__name__)
Action = AuditLog.Action


def _jsonable(value):
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list | tuple | set | frozenset):
        items = [_jsonable(item) for item in value]
        return sorted(items, key=str) if isinstance(value, set | frozenset) else items
    return DjangoJSONEncoder().default(value)


def diff(before: dict, after: dict) -> dict:
    """{champ: [avant, après]} pour les seuls champs qui changent."""
    return {
        key: [_jsonable(before.get(key)), _jsonable(after.get(key))]
        for key in sorted(set(before) | set(after))
        if before.get(key) != after.get(key)
    }


def _ip(request):
    if request is None:
        return None
    from apps.comptes.net import client_ip

    try:
        return str(ipaddress.ip_address(client_ip(request)))
    except ValueError:
        return None


def record(action, *, actor=None, obj=None, changes=None, note="", request=None):
    """Ajoute une entrée. Un échec d'écriture est journalisé mais ne bloque jamais l'action."""
    if actor is not None and not getattr(actor, "is_authenticated", False):
        actor = None
    try:
        # Point de sauvegarde : un échec d'écriture n'annule pas la transaction de l'action.
        with transaction.atomic():
            return AuditLog.objects.create(
                action=action,
                actor=actor,
                object_type=obj._meta.label if obj is not None else "",
                object_id=str(obj.pk) if obj is not None and obj.pk is not None else "",
                object_repr=str(obj)[:200] if obj is not None else "",
                changes=changes or {},
                note=(note or "")[:255],
                ip_address=_ip(request),
            )
    except Exception:  # pragma: no cover - le journal ne doit pas casser une action métier
        logger.exception("Écriture impossible dans le journal d’audit (%s).", action)
        return None
