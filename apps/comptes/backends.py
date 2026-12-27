"""Authentification et droits (cahier des charges v2, § 2).

- EmailBackend : connexion de tous les comptes par e-mail + mot de passe (l'e-mail est unique,
  sans tenir compte des majuscules).
- RoleModelBackend : droits Django habituels (groupes, droits individuels), mais seulement
  pour l'entreprise et l'administrateur. Un client ou un fournisseur placé par erreur dans un
  groupe n'en reçoit aucun droit (RG-ACC-01, RG-ACC-02).
"""

from django.contrib.auth.backends import ModelBackend

from .models import User


class RoleModelBackend(ModelBackend):
    def _get_permissions(self, user_obj, obj, from_name):
        if getattr(user_obj, "role", None) not in (User.Role.MANAGER, User.Role.ADMIN):
            return set()
        return super()._get_permissions(user_obj, obj, from_name)

    def get_all_permissions(self, user_obj, obj=None):
        if getattr(user_obj, "role", None) not in (User.Role.MANAGER, User.Role.ADMIN):
            return set()
        return super().get_all_permissions(user_obj, obj)

    def with_perm(self, perm, is_active=True, include_superusers=True, obj=None):
        team = super().with_perm(perm, is_active, include_superusers, obj)
        return team.filter(role__in=(User.Role.MANAGER, User.Role.ADMIN))


class EmailBackend(RoleModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password or "@" not in username:
            return None
        user = User.objects.filter(email__iexact=username.strip()).first()
        if user is None:
            # Même durée de calcul qu'un compte existant : l'e-mail ne se devine pas au chrono.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
