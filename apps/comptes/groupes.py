"""Fonctions internes de l'entreprise : des groupes Django (cahier des charges v2, § 2).

Une même personne peut en cumuler plusieurs. Le tableau DROITS reprend la matrice du cahier :
L = lecture (view), E = écriture (view, add, change), V = validation (droits propres, ajoutés
avec les écrans qui en ont besoin), — = aucun accès. Les domaines sans modèle à ce stade
(colis, dépenses…) seront complétés par les lots suivants.

Ce tableau est la matrice de départ. Après chaque `migrate` (signal post_migrate), un droit
déclaré est donné à sa fonction une seule fois (OfferedRight en garde la trace). Ensuite,
l'administrateur règle la matrice à l'écran (espace entreprise, « Fonctions et droits ») : un
droit qu'il retire ne revient pas au migrate suivant ; un droit ajouté par un lot futur arrive.
Un compte qui n'est ni « entreprise » ni administrateur ne reçoit aucun droit de ses groupes
(backends.RoleModelBackend, RG-ACC-01 et RG-ACC-02).
"""

import logging

logger = logging.getLogger(__name__)

CATALOGUE = "Catalogue"
COMMANDES = "Commandes"
LOGISTIQUE = "Logistique"
COMPTABLE = "Comptable"
COMMERCIAL = "Responsable commercial"
ADMINISTRATION = "Administration"
FUNCTIONS = [CATALOGUE, COMMANDES, LOGISTIQUE, COMPTABLE, COMMERCIAL, ADMINISTRATION]

DESCRIPTIONS = {
    CATALOGUE: "Crée et modifie les fiches produit ; consulte les prix.",
    COMMANDES: "Suit les commandes et les devis ; peut demander un remboursement.",
    LOGISTIQUE: "Colis, expéditions, douane et remise au client.",
    COMPTABLE: "Paiements, dépenses, rapports et remboursements.",
    COMMERCIAL: "Fiches, prix, marges et taux ; valide commandes et remboursements.",
    ADMINISTRATION: "Tout l'espace entreprise, sauf les utilisateurs et le journal d'audit.",
}

# Domaines de la matrice : modèles concernés (app_label.modèle).
DOMAINS = {
    "fiches": [
        "catalog.category",
        "catalog.product",
        "catalog.productimage",
        "catalog.productvariant",
        "catalog.productstatuslog",
        "sourcing.productproposal",
        "sourcing.proposalvariant",
        "sourcing.proposalphoto",
        "sourcing.proposalevent",
        "sourcing.availabilityconfirmation",
    ],
    "prix": [
        "backoffice.exchangerate",
        "backoffice.exchangeratequote",
        "backoffice.freightrate",
        "backoffice.pricingsettings",
        "backoffice.hscode",
        "backoffice.dutyrate",
        "backoffice.deliveryzone",
        "catalog.productpricetier",
        # Accepter un nouveau prix d'achat annoncé par le fournisseur : « prix » en écriture.
        "catalog.pricehistory",
    ],
    "commandes": [
        "orders.order",
        "orders.orderitem",
        "orders.orderstatuslog",
        "orders.invoice",
        "orders.creditnote",
        "orders.quotation",
        "orders.quotationline",
        # Réclamations par ligne (lot 8) : traitées par qui gère les commandes.
        "claims.claim",
        "claims.claimphoto",
        "claims.review",
    ],
    "missions": [
        "purchase_missions.purchasemission",
        "purchase_missions.missionline",
        "purchase_missions.missionallocation",
        "purchase_missions.purchaseproof",
        "purchase_missions.missionevent",
        "purchase_missions.stockoutcase",
        "orders.salesbatch",
    ],
    # Colis, expéditions, douane, réception et livraisons (lot 6).
    "logistique": [
        "shipments.shipment",
        "shipments.shipmentevent",
        "shipments.customsdeclaration",
        "shipments.parcel",
        "shipments.parcelphoto",
        "shipments.parcelitem",
        "shipments.receivedallocation",
        "shipments.delivery",
        "shipments.deliveryitem",
    ],
    "paiements": [
        "payments.payment",
        "payments.paymentalert",
        "payments.ledgerentry",
        "payments.credit",
    ],
    "remboursements": ["payments.manualoperation"],
    # Les utilisateurs, le journal d'audit et l'administration restent fermés à l'équipe malgré ces
    # droits (acces.admin_required) : ils ouvrent ici l'état des sauvegardes.
    "utilisateurs": ["accounts.user", "auth.group", "audit.auditlog", "backups.backuprun"],
    # Dépenses réelles, répartition, clôture des lots (lot 7).
    "finance": ["finance.expense", "finance.expenseallocation", "finance.lotclosure"],
}

# Droits propres, rattachés à un domaine : (app_label.codename, niveau minimal requis).
EXTRA = {
    "logistique": ["orders.peut_remettre"],  # remise au client avec le code SMS
    # Demander un remboursement, un avoir ou un encaissement manuel (apps/paiements/operations.py).
    "remboursements": ["payments.peut_rembourser"],
}

# Droits de validation (V) : seulement au niveau « E V » de la matrice.
VALIDATION = {
    # Accepter un prix d'achat réel au-delà de la tolérance (RG-MIS-02).
    "missions": ["purchase_missions.peut_valider_prix"],
    # Clôturer un lot : dépenses et marge réelle figées.
    "finance": ["finance.peut_cloturer"],
    # Valider un remboursement demandé par une autre personne (RG-ACC-04).
    "remboursements": ["payments.peut_valider_remboursement"],
}

L, E, EV = "L", "E", "EV"
V = "V"  # remboursements : valider les demandes des autres, sans en créer (Resp. commercial)
DEMANDE = "demande"  # remboursements : créer une demande, sans la valider

DROITS = {
    CATALOGUE: {"fiches": E, "prix": L},
    COMMANDES: {"fiches": L, "commandes": E, "missions": E, "logistique": L, "remboursements": DEMANDE},
    LOGISTIQUE: {"fiches": L, "commandes": L, "missions": E, "logistique": E, "finance": L},
    COMPTABLE: {
        "prix": L,
        "commandes": L,
        "missions": L,
        "logistique": L,
        "paiements": E,
        "remboursements": E,
        "finance": E,
    },
    COMMERCIAL: {
        "fiches": EV,
        "prix": E,
        "commandes": EV,
        "missions": L,
        "logistique": L,
        "paiements": L,
        "remboursements": V,
        "finance": L,
    },
    ADMINISTRATION: {
        "fiches": EV,
        "prix": EV,
        "commandes": EV,
        "missions": EV,
        "logistique": EV,
        "paiements": EV,
        "remboursements": EV,
        "finance": EV,
        "utilisateurs": EV,
    },
}

ACTIONS = {
    L: ["view"],
    E: ["view", "add", "change"],
    EV: ["view", "add", "change", "delete"],
    DEMANDE: ["view", "add"],
    V: ["view"],
}


def level_permissions(domain: str, level: str) -> set[str]:
    """Droits « app_label.codename » d'un domaine à un niveau de la matrice ("" : aucun)."""
    if not level:
        return set()
    perms = set()
    for model in DOMAINS.get(domain, []):
        app_label, name = model.split(".")
        perms.update(f"{app_label}.{action}_{name}" for action in ACTIONS[level])
    if level not in (L, V):
        perms.update(EXTRA.get(domain, []))
    if level in (EV, V):
        perms.update(VALIDATION.get(domain, []))
    return perms


def declared_permissions(function: str) -> set[str]:
    """Droits « app_label.codename » d'une fonction, d'après la matrice de départ."""
    perms = set()
    for domain, level in DROITS[function].items():
        perms |= level_permissions(domain, level)
    return perms


def permission_objects(codes):
    """Objets Permission de droits « app_label.codename » (ceux qui n'existent pas sont ignorés)."""
    from django.contrib.auth.models import Permission

    codes = set(codes)
    found = Permission.objects.filter(
        content_type__app_label__in={c.split(".")[0] for c in codes},
        codename__in={c.split(".")[1] for c in codes},
    ).select_related("content_type")
    return [p for p in found if f"{p.content_type.app_label}.{p.codename}" in codes]


def sync_groups(**kwargs):
    """Crée les groupes et leur donne, une seule fois, chaque droit déclaré. Idempotent.

    Un droit déjà proposé (OfferedRight) n'est plus jamais ajouté : s'il a été retiré à l'écran,
    ce retrait tient. Rien n'est jamais retiré ici.
    """
    from django.contrib.auth.models import Group
    from django.db import connection

    from .models import OfferedRight

    remember = OfferedRight._meta.db_table in connection.introspection.table_names()
    for function in FUNCTIONS:
        group, _created = Group.objects.get_or_create(name=function)
        found = permission_objects(declared_permissions(function))
        if remember:
            offered = set(OfferedRight.objects.filter(group=group).values_list("permission_id", flat=True))
            found = [p for p in found if p.pk not in offered]
            OfferedRight.objects.bulk_create(
                [OfferedRight(group=group, permission=p) for p in found], ignore_conflicts=True
            )
        group.permissions.add(*found)
