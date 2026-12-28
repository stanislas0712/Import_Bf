"""Files d'attente des remboursements, selon les droits de la personne (menu et tableau de bord)."""

from apps.achats.models import StockoutCase
from apps.paiements import operations
from apps.paiements.models import ManualOperation


def refund_queue(user) -> dict:
    """{"to_validate": n} pour qui valide (hors ses propres demandes), {"to_request": n} pour qui demande."""
    queue = {}
    if user.has_perm(operations.VALIDATION):
        queue["to_validate"] = (
            ManualOperation.objects.filter(status=ManualOperation.Status.REQUESTED)
            .exclude(requested_by=user)
            .count()
        )
    if user.has_perm(operations.PERMISSION):
        queue["to_request"] = (
            StockoutCase.objects.filter(status=StockoutCase.Status.OPEN, operation__isnull=True)
            .exclude(choice="")
            .count()
        )
    return queue
