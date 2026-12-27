from django.conf import settings
from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .forms import EmailPasswordResetForm, VerifiedSetPasswordForm

app_name = "accounts"


urlpatterns = [
    path("connexion/", views.login_view, name="login"),
    path("connexion/sms/", views.login_sms, name="login_sms"),
    path("connexion/code/", views.login_code, name="login_code"),
    path("inscription/", views.signup, name="signup"),
    path("deconnexion/", views.logout_view, name="logout"),
    path("compte/profil/", views.profile, name="profile"),
    path("compte/mot-de-passe/", views.password_change, name="password_change"),
    path("compte/verifier-email/<str:token>/", views.verify_email, name="verify_email"),
    path("compte/verifier-email/", views.resend_verification, name="resend_verification"),
    path("compte/sms/", views.sms_preferences, name="sms_preferences"),
    # Mot de passe oublié : lien à durée limitée (PASSWORD_RESET_TIMEOUT), à usage unique.
    path(
        "mot-de-passe-oublie/",
        auth_views.PasswordResetView.as_view(
            form_class=EmailPasswordResetForm,
            template_name="comptes/mdp_oublie.html",
            email_template_name="comptes/emails/mdp_oublie.txt",
            subject_template_name="comptes/emails/mdp_oublie_sujet.txt",
            success_url=reverse_lazy("accounts:password_reset_done"),
            extra_email_context={"reset_hours": settings.PASSWORD_RESET_TIMEOUT // 3600},
        ),
        name="password_reset",
    ),
    path(
        "mot-de-passe-oublie/envoye/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="comptes/mdp_oublie_envoye.html",
            extra_context={"reset_hours": settings.PASSWORD_RESET_TIMEOUT // 3600},
        ),
        name="password_reset_done",
    ),
    path(
        "mot-de-passe-oublie/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            form_class=VerifiedSetPasswordForm,
            template_name="comptes/mdp_nouveau.html",
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "mot-de-passe-oublie/termine/",
        auth_views.PasswordResetCompleteView.as_view(template_name="comptes/mdp_termine.html"),
        name="password_reset_complete",
    ),
]
