"""Matrice des droits à l'écran : un niveau par fonction et par domaine (cahier v2, § 2).

Lecture : le niveau de chaque case se déduit des droits réels du groupe ; une case qui ne
correspond à aucun niveau (droit ajouté à la main dans l'administration) est « personnalisée ».
Écriture : réservée à l'administrateur (vue `company:functions`), case par case, chaque
changement noté au journal d'audit (RG-ACC-03). Les utilisateurs, le journal d'audit et
l'administration Django restent à l'administrateur seul, quel que soit ce tableau.
"""

from django.contrib.auth.models import Group
from django.db import transaction

from apps.journal import services as journal

from .groupes import (
    DEMANDE,
    DESCRIPTIONS,
    DOMAINS,
    EV,
    FUNCTIONS,
    E,
    L,
    V,
    level_permissions,
    permission_objects,
)

CUSTOM = "custom"

LEVEL_LABELS = {
    "": "Aucun accès",
    L: "Lecture",
    DEMANDE: "Demande",
    V: "Validation",
    E: "Écriture",
    EV: "Écriture et validation",
}
# Libellés courts des listes de l'écran (la légende les explique) ; le journal garde LEVEL_LABELS.
CHOICE_LABELS = {
    "": "—",
    L: "Lecture",
    DEMANDE: "Demande",
    V: "Validation",
    E: "Écriture",
    EV: "Écriture + V",
}

DOMAIN_LABELS = {
    "fiches": "Fiches et propositions",
    "prix": "Prix et paramètres",
    "commandes": "Commandes et réclamations",
    "missions": "Missions d'achat",
    "logistique": "Colis et livraisons",
    "paiements": "Paiements",
    "remboursements": "Remboursements",
    "finance": "Dépenses et marges",
    "utilisateurs": "Sauvegardes (état)",
}

# Demande (créer sans valider) et Validation (valider sans créer) : propres aux remboursements,
# pour que la personne qui demande ne soit jamais celle qui valide (RG-ACC-04).
LEVELS = {domain: ["", L, E, EV] for domain in DOMAINS}
LEVELS["remboursements"] = ["", L, DEMANDE, V, E, EV]


class MatrixError(ValueError):
    pass


def _codes(group) -> set[str]:
    return {
        f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.select_related("content_type")
    }


def domain_codes(domain) -> set[str]:
    """Tous les droits qu'un niveau de ce domaine peut donner."""
    codes = set()
    for level in LEVELS[domain]:
        codes |= level_permissions(domain, level)
    return codes


def existing_codes(domain) -> set[str]:
    """Droits du domaine présents en base (un modèle d'une application non migrée n'en a pas)."""
    return {f"{p.content_type.app_label}.{p.codename}" for p in permission_objects(domain_codes(domain))}


def level_of(codes: set[str], domain: str, existing: set[str] | None = None) -> str:
    """Niveau d'une case d'après les droits du groupe, ou CUSTOM s'il n'en correspond aucun."""
    existing = existing_codes(domain) if existing is None else existing
    have = codes & existing
    for level in LEVELS[domain]:
        if have == level_permissions(domain, level) & existing:
            return level
    return CUSTOM


def matrix() -> dict:
    """Tableau pour l'écran : fonctions en colonnes, domaines en lignes."""
    groups = {g.name: g for g in Group.objects.filter(name__in=FUNCTIONS)}
    codes = {name: _codes(group) for name, group in groups.items()}
    functions = [
        {"name": name, "description": DESCRIPTIONS[name], "index": i}
        for i, name in enumerate(FUNCTIONS)
        if name in groups
    ]
    rows = []
    for domain in DOMAINS:
        existing = existing_codes(domain)
        cells = []
        for function in functions:
            level = level_of(codes[function["name"]], domain, existing)
            cells.append(
                {
                    "field": f"{function['index']}-{domain}",
                    "level": level,
                    "function": function["name"],
                }
            )
        rows.append(
            {
                "domain": domain,
                "label": DOMAIN_LABELS[domain],
                "cells": cells,
                "choices": [(level, CHOICE_LABELS[level]) for level in LEVELS[domain]],
            }
        )
    return {"functions": functions, "rows": rows}


@transaction.atomic
def set_level(function: str, domain: str, level: str, actor) -> bool:
    """Règle une case. Renvoie False si rien ne change. Réservé à l'administrateur."""
    if not (actor.is_authenticated and actor.is_active and actor.is_superuser):
        raise MatrixError("Seul l'administrateur règle les droits des fonctions.")
    if function not in FUNCTIONS or domain not in DOMAINS:
        raise MatrixError("Fonction ou domaine inconnu.")
    if level not in LEVELS[domain]:
        raise MatrixError(f"Niveau « {level} » impossible pour « {DOMAIN_LABELS[domain]} ».")
    group = Group.objects.select_for_update().get(name=function)
    before = level_of(_codes(group), domain)
    if before == level:
        return False
    group.permissions.remove(*permission_objects(domain_codes(domain)))
    group.permissions.add(*permission_objects(level_permissions(domain, level)))
    journal.record(
        journal.Action.GROUP_RIGHTS,
        actor=actor,
        obj=group,
        changes={DOMAIN_LABELS[domain]: [LEVEL_LABELS.get(before, "Personnalisé"), LEVEL_LABELS[level]]},
        note=f"{function} : {DOMAIN_LABELS[domain]}",
    )
    return True
