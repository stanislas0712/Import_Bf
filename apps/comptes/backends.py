"""Connexion de l'équipe à l'administration par e-mail + mot de passe.

Les clients n'ont pas de mot de passe (code SMS) : seuls les comptes gestionnaire et
administrateur sont cherchés. L'e-mail est unique, sans tenir compte des majuscules.
"""

from django.contrib.auth.backends import ModelBackend

from .models import User


class StaffEmailBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password or "@" not in username:
            return None
        team = (User.Role.MANAGER, User.Role.ADMIN)
        user = User.objects.filter(email__iexact=username.strip(), role__in=team).first()
        if user is None:
            # Même durée de calcul qu'un compte existant : l'e-mail ne se devine pas au chrono.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
