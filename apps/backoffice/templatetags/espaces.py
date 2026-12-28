"""Pastilles du menu des espaces (refonte A) : le nombre de choses qui attendent la personne.

Chaque compteur n'est calculé que si la personne a le droit de voir la file concernée ; le
fournisseur ne compte que ses propres données.
"""

from django import template

register = template.Library()


def _company(user) -> dict:
    badges = {}
    if user.has_perm("sourcing.view_productproposal"):
        from apps.sourcing.models import ProductProposal

        P = ProductProposal.Status
        badges["proposals"] = ProductProposal.objects.filter(status__in=[P.PROPOSED, P.IN_REVIEW]).count()
    if user.has_perm("catalog.view_product"):
        from apps.catalogue.models import Product

        badges["products"] = Product.objects.exclude(pending_pricing={}).count()
    if user.has_perm("orders.view_quotation"):
        from apps.commandes.models import Quotation

        badges["quotations"] = Quotation.objects.filter(status=Quotation.Status.REQUESTED).count()
    if user.has_perm("purchase_missions.view_purchasemission"):
        from apps.achats import services as missions
        from apps.achats.models import MissionLine, PurchaseMission

        badges["missions"] = (
            PurchaseMission.objects.filter(status=PurchaseMission.Status.DRAFT).count()
            + missions.overdue_missions().count()
            + MissionLine.objects.filter(price_review=MissionLine.PriceReview.PENDING).count()
        )
    if user.has_perm("finance.view_expense"):
        from apps.finance.models import Expense

        badges["expenses"] = Expense.objects.filter(allocated_at__isnull=True).count()
    if user.has_perm("claims.view_claim"):
        from apps.reclamations.models import Claim

        badges["claims"] = Claim.objects.filter(status=Claim.Status.OPEN).count()
    if user.has_perm("payments.view_manualoperation"):
        from apps.reclamations.queues import refund_queue

        badges["refunds"] = sum(refund_queue(user).values())
    return badges


def _supplier(user) -> dict:
    from apps.achats.models import PurchaseMission
    from apps.sourcing.models import AvailabilityConfirmation, ProductProposal

    S = PurchaseMission.Status
    return {
        "proposals": ProductProposal.objects.filter(
            supplier=user, status=ProductProposal.Status.NEEDS_INFO
        ).count(),
        "confirmations": AvailabilityConfirmation.objects.filter(
            supplier=user, status=AvailabilityConfirmation.Status.PENDING
        ).count(),
        "missions": PurchaseMission.objects.filter(supplier=user, status__in=[S.SENT, S.ACCEPTED]).count(),
    }


@register.simple_tag(takes_context=True)
def menu_badges(context, space):
    """{% menu_badges "company" as badges %} : {nom de l'entrée : nombre}."""
    user = context["request"].user
    if not user.is_authenticated:
        return {}
    from apps.notifications.services import unread

    badges = _supplier(user) if space == "supplier" else _company(user)
    badges["messages"] = unread(user)
    return badges


@register.inclusion_tag("espaces/_pastille.html")
def pastille(value):
    return {"value": value or 0}
