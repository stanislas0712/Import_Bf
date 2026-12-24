"""Droits du gestionnaire, donnés par son rôle (pas de groupe à tenir à jour à la main).

L'administrateur est super-utilisateur : il a tous les droits. Le client n'en a aucun.
Le gestionnaire saisit les fiches dans l'espace /fournisseuse/ et, dans l'administration,
consulte les commandes et les fait avancer (sans paiements, remboursements ni journal).
"""

from django.contrib.auth.backends import BaseBackend

MANAGER_PERMISSIONS = frozenset(
    {
        "orders.view_order",
        "orders.change_order",  # actions de changement de statut
        "orders.peut_remettre",  # remise au client avec le code SMS
        "orders.view_orderitem",
        "orders.view_orderstatuslog",
    }
)


class RolePermissionBackend(BaseBackend):
    """N'authentifie personne : ajoute seulement les droits liés au rôle."""

    def get_all_permissions(self, user_obj, obj=None):
        if not user_obj.is_active or getattr(user_obj, "role", None) != "manager" or obj is not None:
            return set()
        return set(MANAGER_PERMISSIONS)

    def has_perm(self, user_obj, perm, obj=None):
        return perm in self.get_all_permissions(user_obj, obj)

    def has_module_perms(self, user_obj, app_label):
        return any(perm.startswith(f"{app_label}.") for perm in self.get_all_permissions(user_obj))
