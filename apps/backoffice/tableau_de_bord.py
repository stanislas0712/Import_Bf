"""Tableau de bord de l'agence : une page de synthèse dans l'administration.

Chaque bloc n'est montré qu'aux personnes qui ont le droit de consulter les
données correspondantes (commandes, produits, journal).
"""

from django.contrib import admin
from django.db.models import Count, Sum
from django.template.response import TemplateResponse
from django.urls import reverse

from apps.catalogue.models import Product
from apps.commandes.models import Order
from apps.journal.models import AuditLog
from apps.paiements.models import LedgerEntry, Payment, PaymentAlert
from apps.sauvegardes import services as sauvegardes
from apps.sauvegardes.models import BackupRun

from .models import ExchangeRate, PricingSettings

OS = Order.Status
PS = Product.Status

# Paiement unique encaissé : tout statut après « payée », hors annulation et remboursement.
COLLECTED = [
    OS.PAID,
    OS.PROCESSING,
    OS.UNAVAILABLE,
    OS.AWAITING_DELIVERY,
    OS.DELIVERED,
    OS.COMPLETED,
    OS.DISPUTED,
]
# À traiter par l'agence sans attendre : payées (lancer l'achat), produit indisponible.
TO_HANDLE = [OS.PAID, OS.UNAVAILABLE]
TO_HANDLE_LIMIT = 10
# Encaissé mais pas encore remis : l'agence doit encore la marchandise.
IN_PROGRESS = COLLECTED[: COLLECTED.index(OS.DELIVERED)]


def _sum(queryset, expression):
    return queryset.aggregate(total=Sum(expression))["total"] or 0


def _orders_block():
    counts = dict(Order.objects.values_list("status").annotate(n=Count("id")))
    changelist = reverse("admin:orders_order_changelist")
    orders = Order.objects
    return {
        "by_status": [
            {
                "label": status.label,
                "count": counts.get(status.value, 0),
                "url": f"{changelist}?status__exact={status.value}",
            }
            for status in OS
        ],
        "collected": _sum(orders.filter(status__in=COLLECTED), "total_xof"),
        "in_progress": _sum(orders.filter(status__in=IN_PROGRESS), "total_xof"),
        "awaiting": _sum(orders.filter(status=OS.PENDING_PAYMENT), "total_xof"),
        "awaiting_count": counts.get(OS.PENDING_PAYMENT, 0),
        "to_handle": list(
            orders.filter(status__in=TO_HANDLE)
            .select_related("client")
            .order_by("updated_at")[:TO_HANDLE_LIMIT]
        ),
        "to_handle_count": sum(counts.get(s, 0) for s in TO_HANDLE),
        "to_handle_url": f"{changelist}?status__in={','.join(TO_HANDLE)}",
    }


def _catalog_block():
    counts = dict(Product.objects.values_list("status").annotate(n=Count("id")))
    changelist = reverse("admin:catalog_product_changelist")
    rate = ExchangeRate.current()
    settings = PricingSettings.current()
    return {
        "to_review": [
            {
                "label": status.label,
                "count": counts.get(status.value, 0),
                "url": f"{changelist}?status__exact={status.value}",
            }
            for status in (PS.PROPOSED, PS.IN_REVIEW, PS.PRICED)
        ],
        "published": counts.get(PS.PUBLISHED, 0),
        "suspended": counts.get(PS.SUSPENDED, 0),
        "price_alerts": Product.objects.filter(price_alert=True).count(),
        "price_alerts_url": f"{changelist}?price_alert__exact=1",
        "rate": rate,
        "alert_threshold": settings.price_alert_threshold if settings else None,
        **_sourcing_counts(),
    }


def _sourcing_counts():
    """Ce qui demande une action (cahier v2, § 8) : propositions, confirmations, ruptures, prix."""
    from apps.catalogue import disponibilite
    from apps.catalogue.models import ProductVariant
    from apps.commandes.models import Quotation
    from apps.sourcing.models import AvailabilityConfirmation, ProductProposal

    stale = disponibilite.stale_before()
    published = Product.objects.filter(status=PS.PUBLISHED)
    return {
        "proposals": ProductProposal.objects.filter(
            status__in=[ProductProposal.Status.PROPOSED, ProductProposal.Status.IN_REVIEW]
        ).count(),
        "stale": ProductVariant.objects.filter(product__in=published, is_active=True, out_of_stock=False)
        .exclude(confirmed_at__gte=stale)
        .count()
        + published.filter(variants__isnull=True).exclude(confirmed_at__gte=stale).count(),
        "out_of_stock": ProductVariant.objects.filter(out_of_stock=True, product__in=published).count(),
        "supplier_prices": AvailabilityConfirmation.objects.filter(
            price_review=AvailabilityConfirmation.PriceReview.PENDING
        ).count(),
        "pending_prices": Product.objects.exclude(pending_pricing={}).count(),
        "quotations": Quotation.objects.filter(status=Quotation.Status.REQUESTED).count(),
    }


def _payments_block():
    ledger = LedgerEntry.objects
    collected = ledger.filter(kind__in=[LedgerEntry.Kind.COLLECTION, LedgerEntry.Kind.CASH])
    return {
        "alerts": PaymentAlert.objects.filter(resolved_at__isnull=True).select_related("payment")[:10],
        "alerts_count": PaymentAlert.objects.filter(resolved_at__isnull=True).count(),
        "alerts_url": reverse("admin:payments_paymentalert_changelist") + "?resolved_at__isempty=1",
        "collected": _sum(collected, "amount_xof"),
        "refunded": -_sum(ledger.filter(kind=LedgerEntry.Kind.REFUND), "amount_xof"),
        "to_credit": -_sum(ledger.filter(kind=LedgerEntry.Kind.TO_CREDIT), "amount_xof"),
        "pending": Payment.objects.filter(status__in=Payment.ACTIVE).count(),
    }


def _unresolved_backup_failure():
    """Dernier échec, s'il n'a pas été suivi d'une réussite du même type."""
    failure = BackupRun.objects.filter(status=BackupRun.Status.FAILED).first()
    if (
        failure
        and not BackupRun.objects.filter(
            kind=failure.kind, status=BackupRun.Status.SUCCESS, started_at__gt=failure.started_at
        ).exists()
    ):
        return failure
    return None


def _backups_block():
    return {
        "database": sauvegardes.last_success(BackupRun.Kind.DATABASE),
        "verified": sauvegardes.last_success(BackupRun.Kind.VERIFY),
        "last_failure": _unresolved_backup_failure(),
        "problems": sauvegardes.freshness_problems(),
        "url": reverse("admin:backups_backuprun_changelist"),
    }


def _without_admin_links(value):
    """Retire les liens vers l'administration Django, fermée à l'équipe (RG-ACC-04) : sinon une 404."""
    if isinstance(value, dict):
        return {key: _without_admin_links(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_admin_links(item) for item in value]
    if isinstance(value, str) and value.startswith(reverse("admin:index")):
        return ""
    return value


def blocks(user) -> dict:
    """Blocs du tableau de bord, chacun réservé à qui a le droit d'en voir les données."""
    found = {
        "orders": _orders_block() if user.has_perm("orders.view_order") else None,
        # Montants encaissés : réservés à qui voit les paiements.
        "money": user.has_perm("payments.view_payment"),
        "catalog": _catalog_block() if user.has_perm("catalog.view_product") else None,
        "payments": _payments_block() if user.has_perm("payments.view_paymentalert") else None,
        "backups": _backups_block() if user.has_perm("backups.view_backuprun") else None,
        "journal": (AuditLog.objects.select_related("actor")[:10] if user.is_superuser else None),
    }
    if user.is_superuser:
        return found
    return _without_admin_links(found)


def dashboard(request):
    context = {**admin.site.each_context(request), "title": "Tableau de bord", **blocks(request.user)}
    return TemplateResponse(request, "admin/tableau_de_bord.html", context)
