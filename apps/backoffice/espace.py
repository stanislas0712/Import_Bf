"""Espace entreprise (/entreprise/) : écrans propres à l'équipe, l'admin Django restant réservé
au technique (cahier v2, § 8). Lot 1 : tableau de bord, utilisateurs et fonctions, journal
d'audit. Les écrans des autres domaines arrivent avec leurs lots ; d'ici là, les liens mènent à
l'administration, selon les droits de chacun."""

from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from apps.comptes import verification
from apps.comptes.acces import company_required
from apps.comptes.forms import CompanyUserCreateForm, UserAccessForm
from apps.comptes.groupes import DESCRIPTIONS, FUNCTIONS
from apps.comptes.models import User
from apps.journal import services as journal
from apps.journal.models import AuditLog

from .tableau_de_bord import blocks

PAGE_SIZE = 30


def _tiles(user, context):
    """Chiffres du haut de page : seulement les blocs que la personne a le droit de voir."""
    tiles = []
    if orders := context["orders"]:
        tiles.append(
            {
                "label": "Commandes à traiter",
                "value": orders["to_handle_count"],
                "icon": "cart-shopping",
                "url": orders["to_handle_url"],
                "ton": "attention",
            }
        )
    if user.has_perm("purchase_missions.view_purchasemission"):
        from apps.achats import services as missions
        from apps.achats.models import PurchaseMission

        url = reverse("company:missions")
        tiles.append(
            {
                "label": "Missions à envoyer",
                "value": PurchaseMission.objects.filter(status=PurchaseMission.Status.DRAFT).count(),
                "icon": "paper-plane",
                "url": f"{url}?statut=draft",
                "ton": "attention",
            }
        )
        late = missions.overdue_missions().count()
        if late:
            tiles.append(
                {
                    "label": "Missions en retard",
                    "value": late,
                    "icon": "clock",
                    "url": f"{url}?statut=en_retard",
                    "ton": "alerte",
                }
            )
    if catalog := context["catalog"]:
        if user.has_perm("sourcing.view_productproposal"):
            tiles.append(
                {
                    "label": "Propositions à examiner",
                    "value": catalog["proposals"],
                    "icon": "paper-plane",
                    "url": reverse("company:proposals"),
                    "ton": "attention",
                }
            )
        tiles.append(
            {
                "label": "Fiches publiées",
                "value": catalog["published"],
                "icon": "store",
                "url": f"{reverse('company:products')}?statut=published",
            }
        )
    if payments := context["payments"]:
        tiles.append(
            {
                "label": "Alertes de paiement",
                "value": payments["alerts_count"],
                "icon": "wallet",
                "url": payments["alerts_url"],
                "ton": "alerte",
            }
        )
    return tiles


@company_required()
def dashboard(request):
    context = blocks(request.user)
    context["tuiles"] = _tiles(request.user, context)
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


@company_required("accounts.view_user")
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


@company_required("accounts.add_user")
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


@company_required("accounts.view_user")
def user_detail(request, pk):
    target = get_object_or_404(User, pk=pk)
    can_edit = request.user.has_perm("accounts.change_user") and target.role != User.Role.CLIENT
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


@company_required("audit.view_auditlog")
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
