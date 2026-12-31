"""Espace entreprise (/entreprise/) : écrans propres à l'équipe, l'admin Django restant réservé
au technique (cahier v2, § 8). Lot 1 : tableau de bord, utilisateurs et fonctions, journal
d'audit. Les écrans des autres domaines arrivent avec leurs lots ; d'ici là, les liens mènent à
l'administration, selon les droits de chacun."""

from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.comptes import verification
from apps.comptes.acces import admin_required, company_required
from apps.comptes.forms import CompanyUserCreateForm, UserAccessForm
from apps.comptes.groupes import DESCRIPTIONS, FUNCTIONS
from apps.comptes.models import User
from apps.journal import services as journal
from apps.journal.models import AuditLog

from .graphiques import DEFAULT_PERIOD, PERIODS, figures
from .tableau_de_bord import blocks

PAGE_SIZE = 30


def _row(count, singular, plural, action, url, badge="", ton=""):
    return {
        "count": count,
        "label": plural if count > 1 else singular,
        "action": action,
        "url": url,
        "badge": badge if count else "",
        "ton": ton,
    }


def _to_handle(user, context):
    """« À traiter » (refonte A3) : une ligne par file d'attente que la personne a le droit de voir.

    Les lignes à zéro restent affichées, en retrait : on voit que la file est vide.
    """
    rows = []
    if user.has_perm("purchase_missions.view_purchasemission"):
        from apps.achats import services as missions
        from apps.achats.models import MissionLine, PurchaseMission, StockoutCase

        url = reverse("company:missions")
        rows.append(
            _row(
                missions.overdue_missions().count(),
                "Mission en retard",
                "Missions en retard",
                "Ouvrir",
                f"{url}?statut=en_retard",
                "En retard",
                "alerte",
            )
        )
        to_review = MissionLine.objects.filter(price_review=MissionLine.PriceReview.PENDING)
        first_review = to_review.order_by("pk").first()
        rows.append(
            _row(
                to_review.count(),
                "Prix d’achat à valider",
                "Prix d’achat à valider",
                "Valider",
                reverse("company:mission", args=[first_review.mission_id]) if first_review else url,
                "Accord",
                "attention",
            )
        )
        stockouts = StockoutCase.objects.filter(status=StockoutCase.Status.OPEN)
        first = stockouts.select_related("mission_line").order_by("created_at").first()
        rows.append(
            _row(
                stockouts.count(),
                "Rupture ouverte",
                "Ruptures ouvertes",
                "Ouvrir",
                reverse("company:mission", args=[first.mission_line.mission_id]) if first else url,
                "Rupture",
                "alerte",
            )
        )
        rows.append(
            _row(
                PurchaseMission.objects.filter(status=PurchaseMission.Status.DRAFT).count(),
                "Mission à envoyer",
                "Missions à envoyer",
                "Envoyer",
                f"{url}?statut=draft",
            )
        )
    if orders := context["orders"]:
        rows.append(
            _row(
                orders["to_handle_count"],
                "Commande payée à traiter",
                "Commandes payées à traiter",
                "Traiter",
                orders["to_handle_url"],
            )
        )
    if user.has_perm("shipments.view_shipment"):
        from apps.expeditions.models import Parcel

        ready = Parcel.objects.filter(shipment__isnull=True, status=Parcel.Status.PACKED).count()
        rows.append(
            _row(
                ready,
                "Colis prêt à expédier",
                "Colis prêts à expédier",
                "Expédier",
                reverse("company:shipments"),
            )
        )
    if user.has_perm("shipments.view_delivery"):
        from apps.commandes.models import Order

        waiting = Order.objects.filter(status=Order.Status.AWAITING_DELIVERY).count()
        rows.append(
            _row(
                waiting,
                "Commande prête à livrer",
                "Commandes prêtes à livrer",
                "Livrer",
                reverse("company:deliveries"),
            )
        )
    if catalog := context["catalog"]:
        products = reverse("company:products")
        if user.has_perm("sourcing.view_productproposal"):
            rows.append(
                _row(
                    catalog["proposals"],
                    "Propositions à examiner",
                    "Propositions à examiner",
                    "Examiner",
                    reverse("company:proposals"),
                )
            )
        if user.has_perm("orders.view_quotation"):
            rows.append(
                _row(
                    catalog["quotations"],
                    "Devis à envoyer",
                    "Devis à envoyer",
                    "Envoyer",
                    reverse("company:quotations"),
                )
            )
        rows.append(
            _row(
                catalog["pending_prices"],
                "Prix recalculé à valider",
                "Prix recalculés à valider",
                "Valider",
                f"{products}?statut=nouveaux_prix",
            )
        )
        rows.append(
            _row(
                catalog["supplier_prices"],
                "Nouveau prix d’achat à examiner",
                "Nouveaux prix d’achat à examiner",
                "Examiner",
                f"{products}?statut=alertes",
            )
        )
        rows.append(
            _row(
                catalog["out_of_stock"],
                "Option en rupture",
                "Options en rupture",
                "Voir",
                f"{products}?statut=ruptures",
            )
        )
    if payments := context["payments"]:
        rows.append(
            _row(
                payments["alerts_count"],
                "Alerte de paiement",
                "Alertes de paiement",
                "Voir",
                payments["alerts_url"],
                "Paiement",
                "alerte",
            )
        )
    if user.has_perm("claims.view_claim"):
        from apps.reclamations.models import Claim

        rows.append(
            _row(
                Claim.objects.filter(status=Claim.Status.OPEN).count(),
                "Réclamation à examiner",
                "Réclamations à examiner",
                "Ouvrir",
                reverse("company:claims") + "?statut=open",
                "Client",
            )
        )
    if user.has_perm("payments.view_manualoperation"):
        from apps.reclamations.queues import refund_queue

        queue, url = refund_queue(user), reverse("company:refunds")
        if "to_validate" in queue:
            rows.append(
                _row(
                    queue["to_validate"],
                    "Remboursement à valider",
                    "Remboursements à valider",
                    "Valider",
                    url,
                    "Validation",
                    "alerte",
                )
            )
        if "to_request" in queue:
            rows.append(
                _row(queue["to_request"], "Rupture à régler", "Ruptures à régler", "Demander", url, "Client")
            )
    # Ce qui attend d'abord ; les files vides ensuite, dans le même ordre (tri stable).
    return sorted(rows, key=lambda row: not row["count"])


@company_required()
def dashboard(request):
    data = figures(request.user, request.GET.get("periode", DEFAULT_PERIOD))
    if request.GET.get("format") == "json":  # changement de période sans recharger la page
        return JsonResponse(data)
    context = blocks(request.user)
    context.update(figures=data, periods=PERIODS)
    context["to_handle"] = _to_handle(request.user, context)
    if context["orders"]:
        context["handle_url"] = (
            reverse("company:missions")
            if request.user.has_perm("purchase_missions.view_purchasemission")
            else context["orders"]["to_handle_url"]
        )
    context["nothing"] = not any(
        (
            context["orders"],
            context["catalog"],
            context["payments"],
            context["backups"],
            context["journal"] is not None,
        )
    )
    return render(request, "entreprise/tableau_de_bord.html", context)


@admin_required
def users(request):
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    team_roles = [User.Role.MANAGER, User.Role.ADMIN, User.Role.SUPPLIER]
    accounts = User.objects.prefetch_related("groups").order_by("role", "last_name", "first_name")
    if role in User.Role.values:
        accounts = accounts.filter(role=role)
    else:
        role = ""
        accounts = accounts.filter(role__in=team_roles)
    if q:
        accounts = accounts.filter(
            Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
        )
    page = Paginator(accounts, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/utilisateurs.html",
        {"page": page, "q": q, "role": role, "roles": User.Role.choices, "functions": _functions()},
    )


def _functions():
    groups = {g.name: g for g in Group.objects.filter(name__in=FUNCTIONS).prefetch_related("user_set")}
    return [
        {
            "name": name,
            "description": DESCRIPTIONS[name],
            "members": groups[name].user_set.count() if name in groups else 0,
        }
        for name in FUNCTIONS
    ]


@admin_required
def user_create(request):
    form = CompanyUserCreateForm(request.POST or None, actor=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            journal.record(
                journal.Action.USER_RIGHTS,
                actor=request.user,
                obj=user,
                changes={"role": [None, user.role], "groups": [[], _group_names(user)]},
                note="Création du compte",
                request=request,
            )
            verification.send_password_link(user, request, activation=True)
        messages.success(request, f"Compte créé. {user.email} a reçu un lien pour choisir son mot de passe.")
        return redirect("company:user", pk=user.pk)
    return render(request, "entreprise/utilisateur_nouveau.html", {"form": form, "countries": form.countries})


def _group_names(user):
    return sorted(user.groups.values_list("name", flat=True))


@admin_required
def user_detail(request, pk):
    target = get_object_or_404(User, pk=pk)
    can_edit = target.role != User.Role.CLIENT
    form = None
    if can_edit:
        form = UserAccessForm(request.POST or None, actor=request.user, target=target)
        if request.method == "POST" and request.POST.get("action") != "lien" and form.is_valid():
            data = form.cleaned_data
            before = {"role": target.role, "is_active": target.is_active, "groups": _group_names(target)}
            with transaction.atomic():
                target.role = data["role"]
                target.is_active = data["is_active"]
                target.save(update_fields=["role", "is_active"])
                target.groups.set(data["functions"] if target.role == User.Role.MANAGER else [])
                after = {"role": target.role, "is_active": target.is_active, "groups": _group_names(target)}
                changes = journal.diff(before, after)
                if changes:
                    journal.record(
                        journal.Action.USER_RIGHTS,
                        actor=request.user,
                        obj=target,
                        changes=changes,
                        request=request,
                    )
            messages.success(request, "Droits enregistrés." if changes else "Aucun changement.")
            return redirect("company:user", pk=target.pk)
    if request.method == "POST" and request.POST.get("action") == "lien" and can_edit:
        verification.send_password_link(target, request)
        messages.success(request, f"Lien envoyé à {target.email}.")
        return redirect("company:user", pk=target.pk)
    history = AuditLog.objects.filter(object_type=User._meta.label, object_id=str(target.pk)).select_related(
        "actor"
    )[:20]
    return render(
        request,
        "entreprise/utilisateur.html",
        {
            "target": target,
            "form": form,
            "own": target.pk == request.user.pk,
            "history": history,
            "groups": _group_names(target),
        },
    )


@admin_required
def audit_log(request):
    action = request.GET.get("action", "")
    entries = AuditLog.objects.select_related("actor")
    if action in AuditLog.Action.values:
        entries = entries.filter(action=action)
    else:
        action = ""
    page = Paginator(entries, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/journal.html",
        {"page": page, "action": action, "actions": AuditLog.Action.choices},
    )
