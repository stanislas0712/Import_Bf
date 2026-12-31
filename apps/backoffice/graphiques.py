"""Chiffres et graphiques du tableau de bord de l'entreprise, pour une période choisie.

Chaque partie n'est calculée et envoyée au navigateur que si la personne a le droit d'en lire
les données : le JSON ne contient jamais un montant que l'écran ne montrerait pas.
Les textes (montants, dates) sont mis en forme ici ; interface/js/tableau.js ne fait que dessiner.
"""

from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Count, ExpressionWrapper, F, IntegerField, Sum
from django.db.models.functions import TruncDate
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format

from apps.catalogue.formats import fcfa
from apps.commandes.models import Order, OrderItem
from apps.comptes.models import User
from apps.paiements.models import LedgerEntry, Payment

from .tableau_de_bord import COLLECTED

OS = Order.Status
PERIODS = {"7": "7 jours", "30": "30 jours", "90": "3 mois", "365": "12 mois"}
DEFAULT_PERIOD = "30"
TOP = 5
NOT_PLACED = (OS.DRAFT, OS.CANCELLED, OS.EXPIRED)
CASH_IN = (LedgerEntry.Kind.COLLECTION, LedgerEntry.Kind.CASH)
# Photo du moment : (libellé, statuts regroupés).
STAGES = [
    ("À payer", (OS.TO_CONFIRM, OS.PENDING_PAYMENT)),
    ("Payées, à lancer", (OS.PAID,)),
    ("En traitement", (OS.PROCESSING,)),
    ("À livrer", (OS.AWAITING_DELIVERY,)),
    ("Livrées depuis le début", (OS.DELIVERED, OS.COMPLETED)),
    ("Litige ou indisponible", (OS.DISPUTED, OS.UNAVAILABLE, OS.REFUNDING)),
]


def _day(value) -> str:
    return date_format(value, "j N")


def _months_back(day: date, n: int) -> date:
    """Premier jour du mois situé n mois avant celui de `day`."""
    index = day.year * 12 + day.month - 1 - n
    return date(index // 12, index % 12 + 1, 1)


def _year_before(day: date) -> date:
    return day - timedelta(days=366 if (day.month, day.day) == (2, 29) else 365)


class Window:
    """Période affichée, découpée en jours, semaines ou mois, et période de comparaison."""

    def __init__(self, code: str, today: date | None = None):
        self.code = code if code in PERIODS else DEFAULT_PERIOD
        self.end = today or timezone.localdate()
        if self.code == "365":
            starts = [_months_back(self.end, n) for n in range(11, -1, -1)]
            self.previous = (_months_back(self.end, 23), _year_before(self.end))
            self.labels = [date_format(s, "N Y") for s in starts]
            self.titles = [date_format(s, "F Y") for s in starts]
        else:
            step = 7 if self.code == "90" else 1
            count = 13 if self.code == "90" else int(self.code)
            first = self.end - timedelta(days=step * count - 1)
            starts = [first + timedelta(days=step * i) for i in range(count)]
            self.previous = (first - timedelta(days=step * count), first - timedelta(days=1))
            self.labels = [_day(s) for s in starts]
            self.titles = (
                [f"Du {_day(s)} au {_day(s + timedelta(days=6))}" for s in starts]
                if step == 7
                else [date_format(s, "l j F") for s in starts]
            )
        self.starts, self.start = starts, starts[0]
        self.unit = {"365": "par mois", "90": "par semaine"}.get(self.code, "par jour")

    def series(self, by_day: dict) -> list[int]:
        """Totaux par jour → totaux par tranche affichée (0 quand il ne s'est rien passé)."""
        values = [0] * len(self.starts)
        for day, amount in by_day.items():
            if self.start <= day <= self.end:
                index = next(i for i in range(len(self.starts) - 1, -1, -1) if self.starts[i] <= day)
                values[index] += amount
        return values

    def before(self, by_day: dict) -> int:
        return sum(amount for day, amount in by_day.items() if self.previous[0] <= day <= self.previous[1])


def _by_day(queryset, field, value, window) -> dict:
    """{jour : total} depuis le début de la période de comparaison. `field` : date et heure."""
    rows = (
        queryset.filter(**{f"{field}__date__gte": window.previous[0]})
        .annotate(jour=TruncDate(field))
        .order_by()
        .values_list("jour")
        .annotate(total=value)
    )
    return {day: total or 0 for day, total in rows}


def _kpi(code, label, now, before, series=None, *, money=False, good_when_up=True, hint="", color=1):
    change = None if not before else round((now - before) * 100 / abs(before))
    text = ""
    if change is not None:
        sign = "+" if change > 0 else "−" if change < 0 else ""
        # Au-delà de 10 fois plus, un pourcentage ne se lit plus : « × 12 ».
        text = f"× {round(now / before)}" if change >= 1000 else f"{sign}{abs(change)} %"
    tone = "neutre"
    if change and good_when_up is not None:
        tone = "ok" if (change > 0) == good_when_up else "alerte"
    return {
        "code": code,
        "label": label,
        "text": fcfa(now) if money else str(now),
        "change": text,
        "tone": tone,
        "color": color,
        "before": f"{fcfa(before) if money else before} sur la période précédente",
        "hint": hint,
        "series": series or [],
    }


def _margins(window) -> dict:
    """{jour de commande : marge réelle} des commandes payées, période de comparaison comprise."""
    from apps.finance import services as finance

    items = OrderItem.objects.filter(
        order__status__in=COLLECTED, order__created_at__date__gte=window.previous[0]
    ).select_related("order")
    by_day = defaultdict(int)
    for result in finance.item_results(items):
        by_day[timezone.localdate(result["item"].order.created_at)] += result["margin_real"]
    return by_day


def _top_products(window, money) -> list[dict]:
    amount = ExpressionWrapper(F("unit_price_xof") * F("quantity"), output_field=IntegerField())
    rows = (
        OrderItem.objects.filter(order__status__in=COLLECTED, order__created_at__date__gte=window.start)
        .order_by()
        .values("product_id")
        .annotate(quantity_sold=Sum("quantity"), amount=Sum(amount))
    )
    rows = list(rows)
    ranked = {
        "quantity": sorted(rows, key=lambda r: (-r["quantity_sold"], r["product_id"]))[:TOP],
        "amount": sorted(rows, key=lambda r: (-r["amount"], r["product_id"]))[:TOP] if money else [],
    }
    from apps.catalogue.models import Product

    names = dict(
        Product.objects.filter(pk__in={r["product_id"] for top in ranked.values() for r in top}).values_list(
            "pk", "name"
        )
    )
    return {
        "quantity": [
            {
                "label": names[r["product_id"]],
                "value": r["quantity_sold"],
                "text": f"{r['quantity_sold']} vendus",
            }
            if r["quantity_sold"] > 1
            else {"label": names[r["product_id"]], "value": 1, "text": "1 vendu"}
            for r in ranked["quantity"]
        ],
        "amount": [
            {"label": names[r["product_id"]], "value": r["amount"], "text": fcfa(r["amount"])}
            for r in ranked["amount"]
        ],
    }


@translation.override("fr")  # les textes de la page sont en français, les dates aussi
def figures(user, code=DEFAULT_PERIOD, today=None) -> dict:
    """Tout ce que le tableau de bord dessine, selon les droits de `user`."""
    window = Window(code, today)
    can_orders = user.has_perm("orders.view_order")
    can_money = user.has_perm("payments.view_payment")
    can_finance = user.has_perm("finance.view_expense")
    kpis, flows = [], []
    data = {
        "period": window.code,
        "period_label": PERIODS[window.code],
        "unit": window.unit,
        "labels": window.labels,
        "titles": window.titles,
    }

    if can_money:
        entries = LedgerEntry.objects.filter(kind__in=CASH_IN)
        by_day = _by_day(entries, "created_at", Sum("amount_xof"), window)
        series = window.series(by_day)
        refunded = -(
            LedgerEntry.objects.filter(
                kind=LedgerEntry.Kind.REFUND, created_at__date__gte=window.start
            ).aggregate(t=Sum("amount_xof"))["t"]
            or 0
        )
        kpis.append(
            _kpi(
                "collected",
                "Encaissé",
                sum(series),
                window.before(by_day),
                series,
                money=True,
                hint=f"dont {fcfa(refunded)} remboursés" if refunded else "",
            )
        )
        flows.append({"code": "collected", "label": "Encaissé", "color": 1, "values": series})
        operators = (
            Payment.objects.filter(
                paid_at__date__gte=window.start,
                status__in=(
                    Payment.Status.SUCCEEDED,
                    Payment.Status.PARTLY_REFUNDED,
                    Payment.Status.REFUNDED,
                ),
            )
            .exclude(kind=Payment.Kind.REFUND)
            .order_by()
            .values_list("operator")
            .annotate(total=Sum("amount_xof"))
        )
        data["operators"] = [
            {"label": Payment.Operator(op).label, "value": total, "text": fcfa(total)}
            for op, total in sorted(operators, key=lambda row: -row[1])
        ]

    if can_orders:
        placed = Order.objects.exclude(status__in=NOT_PLACED)
        by_day = _by_day(placed, "created_at", Count("id"), window)
        series = window.series(by_day)
        count, count_before = sum(series), window.before(by_day)
        kpis.append(
            _kpi("orders", "Commandes", count, count_before, series, hint="hors annulées et expirées")
        )
        data["orders"] = series
        counts = dict(Order.objects.order_by().values_list("status").annotate(n=Count("id")))
        listing = reverse("company:orders")
        data["stages"] = [
            {
                "label": label,
                "value": total,
                "text": str(total),
                "url": f"{listing}?statut={','.join(statuses)}" if total else "",
            }
            for label, statuses in STAGES
            for total in [sum(counts.get(s, 0) for s in statuses)]
        ]
        data["top"] = _top_products(window, can_money)
        if can_money:
            totals = _by_day(placed, "created_at", Sum("total_xof"), window)
            sales = window.series(totals)
            kpis.append(
                _kpi(
                    "basket",
                    "Panier moyen",
                    round(sum(sales) / count) if count else 0,
                    round(window.before(totals) / count_before) if count_before else 0,
                    [round(t / n) if n else 0 for t, n in zip(sales, series, strict=True)],
                    money=True,
                )
            )

    if can_finance:
        from apps.finance.models import Expense

        expenses = Expense.objects.filter(paid_on__gte=window.previous[0], paid_on__lte=window.end)
        by_day = dict(expenses.order_by().values_list("paid_on").annotate(total=Sum("amount_xof")))
        series = window.series(by_day)
        kpis.append(
            _kpi(
                "expenses",
                "Dépenses",
                sum(series),
                window.before(by_day),
                series,
                money=True,
                color=2,
                good_when_up=None,  # dépenser plus n'est ni bon ni mauvais en soi : on achète pour vendre
            )
        )
        flows.append({"code": "expenses", "label": "Dépenses", "color": 2, "values": series})
        kinds = (
            expenses.filter(paid_on__gte=window.start)
            .order_by()
            .values_list("kind")
            .annotate(total=Sum("amount_xof"))
        )
        data["expense_kinds"] = [
            {"label": Expense.Kind(kind).label, "value": total, "text": fcfa(total)}
            for kind, total in sorted(kinds, key=lambda row: -row[1])
        ]
        by_day = _margins(window)
        series = window.series(by_day)
        kpis.append(
            _kpi(
                "margin",
                "Marge",
                sum(series),
                window.before(by_day),
                series,
                money=True,
                hint="sur les commandes payées",
            )
        )

    if user.has_perm("accounts.view_user"):
        clients = User.objects.filter(role=User.Role.CLIENT)
        by_day = _by_day(clients, "date_joined", Count("id"), window)
        series = window.series(by_day)
        kpis.append(_kpi("clients", "Nouveaux clients", sum(series), window.before(by_day), series))

    data["kpis"] = kpis
    if flows:
        data["flows"] = flows
    return data
