"""Fonctions et droits (espace entreprise) : la matrice des droits, réglée par l'administrateur.

Réservé à l'administrateur (404 pour tous les autres, équipe comprise). Chaque case changée est
notée au journal d'audit (apps/comptes/matrice.py).
"""

from django.contrib import messages
from django.contrib.auth.models import Group
from django.db.models import Count, Q
from django.shortcuts import redirect, render

from apps.comptes import matrice
from apps.comptes.acces import admin_required
from apps.comptes.models import User


@admin_required
def functions(request):
    table = matrice.matrix()
    if request.method == "POST":
        changed, errors = [], []
        for row in table["rows"]:
            for cell in row["cells"]:
                wanted = request.POST.get(cell["field"])
                if wanted is None or wanted == cell["level"]:
                    continue  # case absente ou inchangée (une case personnalisée reste telle quelle)
                try:
                    if matrice.set_level(cell["function"], row["domain"], wanted, request.user):
                        changed.append(f"{cell['function']} · {row['label']}")
                except matrice.MatrixError as exc:
                    errors.append(str(exc))
        for error in errors:
            messages.error(request, error)
        if changed:
            messages.success(request, f"Droits modifiés : {' ; '.join(changed)}.")
        elif not errors:
            messages.info(request, "Aucun changement.")
        return redirect("company:functions")
    members = dict(
        Group.objects.filter(name__in=[f["name"] for f in table["functions"]])
        .annotate(n=Count("user", filter=Q(user__is_active=True, user__role=User.Role.MANAGER)))
        .values_list("name", "n")
    )
    for function in table["functions"]:
        function["members"] = members.get(function["name"], 0)
    return render(request, "entreprise/fonctions.html", table)
