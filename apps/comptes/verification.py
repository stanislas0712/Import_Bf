"""Vérification de l'e-mail par lien signé (cahier v2, § 2 : avant la première commande).

Le lien porte l'identifiant du compte et l'e-mail à vérifier, signés avec SECRET_KEY et datés :
il expire après EMAIL_VERIFICATION_MAX_AGE secondes et ne vaut plus rien si l'e-mail change.
"""

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.notifications import services as notifications

from .models import User

SALT = "comptes.verification-email"
RESEND_SECONDS = 60


def make_token(user: User) -> str:
    return signing.dumps({"u": user.pk, "e": user.email.lower()}, salt=SALT, compress=True)


def send_link(user: User, request=None) -> bool:
    """Envoie le lien, au plus une fois par minute et par compte. Renvoie False si trop tôt."""
    if not user.email or not cache.add(f"verif-email:{user.pk}", 1, RESEND_SECONDS):
        return False
    path = reverse("accounts:verify_email", args=[make_token(user)])
    url = (
        settings.SITE_URL.rstrip("/") + path
        if settings.SITE_URL or request is None
        else request.build_absolute_uri(path)
    )
    days = settings.EMAIL_VERIFICATION_MAX_AGE // 86400
    notifications.email_user(
        user.email,
        f"Confirmez votre adresse e-mail – {settings.SITE_NAME}",
        f"Bonjour {user.get_short_name()},\n\n"
        f"Pour confirmer votre adresse e-mail et pouvoir commander, ouvrez ce lien :\n{url}\n\n"
        f"Il est valable {days} jour(s). Si vous n'avez pas créé de compte, ignorez ce message.\n\n"
        f"{settings.SITE_NAME}",
    )
    return True


def confirm(token: str) -> User | None:
    """Marque l'e-mail comme vérifié si le lien est valide. Renvoie le compte, sinon None."""
    try:
        data = signing.loads(token, salt=SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
    except signing.BadSignature:  # comprend SignatureExpired
        return None
    user = User.objects.filter(pk=data.get("u"), is_active=True).first()
    if user is None or user.email.lower() != data.get("e"):
        return None
    if not user.email_verified_at:
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email_verified_at"])
    return user


def send_password_link(user: User, request=None, *, activation=False) -> None:
    """Lien pour choisir un mot de passe : compte créé par un administrateur (activation) ou
    renvoi. Même lien que « mot de passe oublié » : usage unique, PASSWORD_RESET_TIMEOUT."""
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    path = reverse(
        "accounts:password_reset_confirm",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    url = (
        settings.SITE_URL.rstrip("/") + path
        if settings.SITE_URL or request is None
        else request.build_absolute_uri(path)
    )
    hours = settings.PASSWORD_RESET_TIMEOUT // 3600
    intro = (
        f"Un compte « {user.get_role_display()} » vient d'être créé pour vous sur {settings.SITE_NAME}."
        if activation
        else "Voici un nouveau lien pour choisir votre mot de passe."
    )
    notifications.email_user(
        user.email,
        f"Choisissez votre mot de passe – {settings.SITE_NAME}",
        f"Bonjour {user.get_short_name()},\n\n{intro}\n\n"
        f"Pour choisir votre mot de passe, ouvrez ce lien :\n{url}\n\n"
        f"Il est valable {hours} heure(s) et ne sert qu'une fois. "
        "Passé ce délai, utilisez « Mot de passe oublié » "
        f"sur la page de connexion.\n\n{settings.SITE_NAME}",
    )
