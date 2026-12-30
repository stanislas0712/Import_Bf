"""Double authentification (TOTP) de l'équipe dans l'administration, si ADMIN_2FA est activé.

Désactivée par défaut : l'e-mail et le mot de passe suffisent. Avec ADMIN_2FA=True, après le
mot de passe, un membre de l'équipe saisit le code à 6 chiffres de son application
d'authentification (Google Authenticator, Microsoft Authenticator, FreeOTP…). À la première
connexion, il associe son téléphone en scannant un QR code.
"""

from base64 import b32encode

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django_otp import login as otp_login
from django_otp import user_has_device
from django_otp.plugins.otp_totp.models import TOTPDevice

DEVICE_NAME = "Application d’authentification"
# Espaces de l'équipe protégés par la double authentification, en plus de l'administration.
TEAM_PREFIXES = ("/entreprise/", "/gestionnaire/")


def enabled() -> bool:
    return getattr(settings, "ADMIN_2FA", False)


def is_team_member(user) -> bool:
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def admin_prefix() -> str:
    return f"/{settings.ADMIN_URL}"


def _home(user) -> str:
    """Après le code : l'administration pour l'administrateur, l'espace entreprise pour l'équipe."""
    return reverse("admin:index" if user.is_superuser else "company:dashboard")


def _next_url(request):
    url = request.POST.get("next") or request.GET.get("next") or ""
    if url and url_has_allowed_host_and_scheme(url, {request.get_host()}, require_https=request.is_secure()):
        return url
    return _home(request.user)


def _clean_token(raw) -> str:
    return "".join(ch for ch in (raw or "") if ch.isdigit())[:8]


def _qr_svg(data: str) -> str:
    image = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    return image.to_string(encoding="unicode")


@login_required(login_url="admin:login")
def setup(request):
    """Première connexion : associer l'application d'authentification."""
    user = request.user
    if not is_team_member(user):
        return redirect("catalog:home")
    if not enabled():
        return redirect(_home(user))
    if user_has_device(user):
        return redirect("deux_facteurs:verifier")
    device, _ = TOTPDevice.objects.get_or_create(user=user, confirmed=False, defaults={"name": DEVICE_NAME})
    error = None
    if request.method == "POST":
        with transaction.atomic():
            device = TOTPDevice.objects.select_for_update().get(pk=device.pk)
            allowed, _ = device.verify_is_allowed()
            if allowed and device.verify_token(_clean_token(request.POST.get("token"))):
                device.confirmed = True
                device.save(update_fields=["confirmed"])
                TOTPDevice.objects.filter(user=user, confirmed=False).delete()
                otp_login(request, device)
                messages.success(request, "Double authentification activée.")
                return redirect(_next_url(request))
            error = "Code incorrect. Vérifiez l’heure de votre téléphone et réessayez."
    # Clé à saisir à la main si le QR code ne passe pas (base32, comme dans le QR code).
    manual_key = b32encode(device.bin_key).decode().rstrip("=")
    context = {
        "qr_svg": mark_safe(_qr_svg(device.config_url)),  # nosec B308 B703 (SVG produit par qrcode)
        "manual_key": " ".join(manual_key[i : i + 4] for i in range(0, len(manual_key), 4)),
        "error": error,
        "next": _next_url(request),
        "title": "Activer la double authentification",
    }
    return render(request, "comptes/deux_facteurs/activer.html", context)


@login_required(login_url="admin:login")
def verify(request):
    """Connexions suivantes : saisir le code de l'application."""
    user = request.user
    if not is_team_member(user):
        return redirect("catalog:home")
    if not enabled():
        return redirect(_home(user))
    if not user_has_device(user):
        return redirect("deux_facteurs:activer")
    if user.is_verified():
        return redirect(_next_url(request))
    error = None
    if request.method == "POST":
        token = _clean_token(request.POST.get("token"))
        with transaction.atomic():
            for device in TOTPDevice.objects.select_for_update().filter(user=user, confirmed=True):
                allowed, _ = device.verify_is_allowed()
                if not allowed:
                    error = "Trop d’essais. Patientez quelques instants avant de réessayer."
                    break
                if device.verify_token(token):
                    otp_login(request, device)
                    return redirect(_next_url(request))
            else:
                error = "Code incorrect."
    return render(
        request,
        "comptes/deux_facteurs/verifier.html",
        {"error": error, "next": _next_url(request), "title": "Code de vérification"},
    )


class StaffTwoFactorMiddleware:
    """Avec ADMIN_2FA, bloque l'administration, l'espace entreprise et l'espace gestionnaire tant
    que le membre de l'équipe n'a pas saisi son code."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path
        if (
            enabled()
            and user is not None
            and is_team_member(user)
            and path.startswith((admin_prefix(), *TEAM_PREFIXES))
            and not path.startswith(self._exempt_prefixes())
            and not user.is_verified()
        ):
            target = "deux_facteurs:verifier" if user_has_device(user) else "deux_facteurs:activer"
            return redirect(f"{reverse(target)}?next={path}")
        return self.get_response(request)

    @staticmethod
    def _exempt_prefixes():
        prefix = admin_prefix()
        return (f"{prefix}securite/", f"{prefix}login/", f"{prefix}logout/")


def limit_staff_session(sender, request, user, **kwargs):
    """Session de l'équipe : courte et fermée avec le navigateur (signal user_logged_in)."""
    if is_team_member(user) and request is not None and hasattr(request, "session"):
        request.session.set_expiry(settings.STAFF_SESSION_SECONDS)
