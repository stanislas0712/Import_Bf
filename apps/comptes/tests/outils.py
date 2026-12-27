"""Outils de test partagés."""

from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice


def login_team(client, user):
    """Connecte un membre de l'équipe comme après mot de passe + code TOTP validé."""
    client.force_login(user)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first() or TOTPDevice.objects.create(
        user=user, name="test", confirmed=True
    )
    session = client.session
    session[DEVICE_ID_SESSION_KEY] = device.persistent_id
    session.save()
    return client


def client_verifie(phone, **extra):
    """Client à l'e-mail confirmé : il peut commander (cahier v2, § 2)."""
    from django.utils import timezone

    from apps.comptes.models import User

    extra.setdefault("email", f"client{phone.strip('+')}@exemple.test")
    return User.objects.create_user(phone=phone, email_verified_at=timezone.now(), **extra)


def entreprise(phone, *functions, **extra):
    """Compte « entreprise » avec ses fonctions (groupes Django, apps/comptes/groupes.py)."""
    from django.contrib.auth.models import Group

    from apps.comptes.models import User

    user = User.objects.create_user(phone=phone, role=User.Role.MANAGER, **extra)
    user.groups.add(*Group.objects.filter(name__in=functions))
    return user
