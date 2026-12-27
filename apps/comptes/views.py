"""Comptes : connexion par e-mail et mot de passe pour tous, code SMS en secours pour les clients,
inscription, vérification de l'e-mail, profil (cahier des charges v2, § 2)."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import verification
from .forms import LoginForm, ProfileForm, SignupForm
from .models import User
from .net import client_ip
from .otp import OTPError, normalize_phone, request_otp, verify_otp
from .telephone import phone_countries

SESSION_PHONE = "otp_phone"
SESSION_NEXT = "otp_next"


def _safe_next(request, url, default="/"):
    if url and url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()):
        return url
    return default


def home_for(user) -> str:
    """Espace d'arrivée selon le rôle."""
    if user.is_company:
        return reverse("company:dashboard")
    if user.is_supplier:
        return reverse("supplier:home")
    return "/"


def _login(request, user, backend=None):
    """Ouvre la session ; le panier du visiteur suit le client après connexion."""
    cart = request.session.get("cart")
    login(request, user, backend=backend)
    if cart:
        request.session["cart"] = cart


def _can_use_sms_login(user) -> bool:
    """Le code SMS ne suffit que pour un client : jamais pour l'entreprise, un administrateur
    ni un fournisseur."""
    return user.role == User.Role.CLIENT and not user.is_staff and not user.is_superuser


def login_view(request):
    """Connexion commune : e-mail + mot de passe, puis l'espace du rôle (ou la page demandée)."""
    if request.user.is_authenticated:
        return redirect(_safe_next(request, request.GET.get("next"), home_for(request.user)))
    form = LoginForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        _login(request, user)
        messages.success(request, "Vous êtes connecté.")
        return redirect(_safe_next(request, request.POST.get("next"), home_for(user)))
    return render(request, "comptes/login.html", {"form": form, "next": request.GET.get("next", "")})


def signup(request):
    if request.user.is_authenticated:
        return redirect(home_for(request.user))
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        _login(request, user, backend="apps.comptes.backends.EmailBackend")
        verification.send_link(user, request)
        messages.success(
            request,
            f"Compte créé. Un lien de confirmation a été envoyé à {user.email} : "
            "ouvrez-le avant de commander.",
        )
        return redirect(_safe_next(request, request.POST.get("next"), "/"))
    return render(request, "comptes/inscription.html", {"form": form, "next": request.GET.get("next", "")})


def verify_email(request, token):
    user = verification.confirm(token)
    if user is None:
        messages.error(
            request,
            "Ce lien n'est plus valable (expiré, déjà remplacé, ou e-mail modifié). "
            "Connectez-vous et demandez un nouveau lien depuis votre profil.",
        )
        return redirect("accounts:profile" if request.user.is_authenticated else "accounts:login")
    messages.success(request, "Adresse e-mail confirmée. Vous pouvez commander.")
    return redirect("accounts:profile" if request.user.is_authenticated else "accounts:login")


@login_required
@require_POST
def resend_verification(request):
    user = request.user
    if user.email_verified:
        messages.info(request, "Votre adresse e-mail est déjà confirmée.")
    elif verification.send_link(user, request):
        messages.success(
            request, f"Lien envoyé à {user.email}. Pensez à regarder dans les courriers indésirables."
        )
    else:
        messages.info(
            request, "Un lien vient d'être envoyé. Patientez une minute avant d'en demander un autre."
        )
    return redirect(_safe_next(request, request.POST.get("next"), reverse("accounts:profile")))


@login_required
def profile(request):
    user = request.user
    old_email = user.email
    form = ProfileForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        changed = user.email.lower() != (old_email or "").lower()
        if changed:
            user.email_verified_at = None
        user.save()
        if changed:
            verification.send_link(user, request)
            messages.success(
                request,
                f"Profil enregistré. Confirmez votre nouvel e-mail avec le lien envoyé à {user.email}.",
            )
        else:
            messages.success(request, "Profil enregistré.")
        return redirect("accounts:profile")
    return render(request, "comptes/profil.html", {"form": form, "countries": phone_countries()})


@login_required
def password_change(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    for field in form.fields.values():
        field.widget.attrs["class"] = "field"
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)  # les autres sessions sont fermées, pas celle-ci
        messages.success(request, "Mot de passe modifié.")
        return redirect("accounts:profile")
    return render(request, "comptes/mot_de_passe.html", {"form": form})


def login_sms(request):
    """Connexion de secours d'un client : son numéro, puis un code par SMS.

    Le code n'est envoyé que si un compte client existe pour ce numéro ; la page qui suit est la
    même dans tous les cas, pour ne pas révéler quels numéros ont un compte."""
    if request.user.is_authenticated:
        return redirect(_safe_next(request, request.GET.get("next"), home_for(request.user)))
    error = None
    phone_input = ""
    if request.method == "POST":
        phone_input = request.POST.get("phone", "")
        country = request.POST.get("country", "")
        try:
            phone = normalize_phone(phone_input, country)
            code = None
            if User.objects.filter(phone=phone, role=User.Role.CLIENT, is_active=True).exists():
                code = request_otp(phone, ip=client_ip(request))
        except OTPError as exc:
            error = str(exc)
        else:
            request.session[SESSION_PHONE] = phone
            request.session[SESSION_NEXT] = _safe_next(request, request.POST.get("next"))
            if code and settings.OTP_SHOW_CODE:
                messages.info(request, f"Mode développement : votre code est {code}.")
            return redirect("accounts:login_code")
    return render(
        request,
        "comptes/login_phone.html",
        {
            "error": error,
            "phone": phone_input,
            "next": request.GET.get("next", ""),
            "countries": phone_countries(),
            "country": request.POST.get("country", "BF"),
        },
    )


def login_code(request):
    """Étape 2 : le client saisit le code reçu par SMS. Aucun compte n'est créé ici."""
    phone = request.session.get(SESSION_PHONE)
    if not phone:
        return redirect("accounts:login_sms")
    error = None
    if request.method == "POST":
        user = User.objects.filter(phone=phone).first()
        if user is None or not _can_use_sms_login(user):
            # Pas de compte client : même message qu'un mauvais code.
            error = "Code incorrect."
        else:
            try:
                ok = verify_otp(phone, request.POST.get("code", ""))
            except OTPError as exc:
                error = str(exc)
            else:
                if not ok:
                    error = "Code incorrect."
                elif not user.is_active:
                    error = "Ce compte est désactivé."
                else:
                    next_url = request.session.get(SESSION_NEXT, "/")
                    _login(request, user, backend="apps.comptes.backends.RoleModelBackend")
                    messages.success(request, "Vous êtes connecté.")
                    return redirect(next_url)
    return render(request, "comptes/login_code.html", {"phone": phone, "error": error})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("/")


@login_required
@require_POST
def sms_preferences(request):
    """Le client active ou coupe les SMS de suivi de commande (les codes de connexion restent envoyés)."""
    enabled = request.POST.get("sms_notifications") == "on"
    request.user.sms_notifications = enabled
    request.user.save(update_fields=["sms_notifications"])
    messages.success(request, "SMS de suivi activés." if enabled else "SMS de suivi désactivés.")
    return redirect("orders:list")
