"""Tableau de bord de l'agence : une page de synthèse dans l'administration.

Chaque bloc n'est montré qu'aux personnes qui ont le droit de consulter les
données correspondantes (commandes, produits, journal).
"""

from django.contrib import admin
from django.db.models import Count, F, Sum
from django.template.response import TemplateResponse
from django.urls import reverse

from apps.catalogue.models import Product
from apps.commandes.models import Order
from apps.journal.models import AuditLog
from apps.paiements.models import LedgerEntry, Payment, PaymentAlert

from .models import ExchangeRate, PricingSettings

OS = Order.Status
PS = Product.Status

# Acompte encaissé : tout statut après « acompte payé », sauf annulée.
DEPOSIT_COLLECTED = [
    OS.DEPOSIT_PAID,
    OS.SENT_TO_SUPPLIER,
    OS.PURCHASED,
    OS.SHIPPED,
    OS.ARRIVED,
    OS.BALANCE_PAID,
    OS.DELIVERED,
]
BALANCE_COLLECTED = [OS.BALANCE_PAID, OS.DELIVERED]
BALANCE_TO_COME = [OS.DEPOSIT_PAID, OS.SENT_TO_SUPPLIER, OS.PURCHASED, OS.SHIPPED]


def _sum(queryset, expression):
    return queryset.aggregate(total=Sum(expression))["total"] or 0


def _orders_block():
    counts = dict(Order.objects.values_list("status").annotate(n=Count("id")))
    changelist = reverse("admin:orders_order_changelist")
    balance = F("total_xof") - F("deposit_xof")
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
        "deposits": _sum(orders.filter(status__in=DEPOSIT_COLLECTED), "deposit_xof"),
        "balances": _sum(orders.filter(status__in=BALANCE_COLLECTED), balance),
        "balances_due": _sum(orders.filter(status=OS.ARRIVED), balance),
        "balances_due_count": counts.get(OS.ARRIVED, 0),
        "balances_to_come": _sum(orders.filter(status__in=BALANCE_TO_COME), balance),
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


def dashboard(request):
    user = request.user
    context = {
        **admin.site.each_context(request),
        "title": "Tableau de bord",
        "orders": _orders_block() if user.has_perm("orders.view_order") else None,
        # Montants encaissés : réservés à qui voit les paiements (pas le gestionnaire).
        "money": user.has_perm("payments.view_payment"),
        "catalog": _catalog_block() if user.has_perm("catalog.view_product") else None,
        "payments": _payments_block() if user.has_perm("payments.view_paymentalert") else None,
        "journal": (
            AuditLog.objects.select_related("actor")[:10] if user.has_perm("audit.view_auditlog") else None
        ),
    }
    return TemplateResponse(request, "admin/tableau_de_bord.html", context)
