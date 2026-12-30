from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path, re_path
from django.views.generic import RedirectView

from apps.backoffice.tableau_de_bord import dashboard
from apps.comptes.acces import is_admin
from apps.comptes.forms import AdminEmailLoginForm


def healthcheck(request):
    """Utilisé par Docker/Nginx pour vérifier que l'application répond."""
    return JsonResponse({"status": "ok"})


admin.site.site_header = "Import Chine – Burkina · Back-office"
admin.site.site_title = "Back-office"
# Connexion de l'administrateur : e-mail + mot de passe (l'équipe passe par /connexion/).
admin.site.login_form = AdminEmailLoginForm
# Un compte « entreprise » a is_staff, mais l'administration est réservée à l'administrateur.
admin.site.has_permission = lambda request: is_admin(request.user)

urlpatterns = [
    # Double authentification de l'équipe, déclarée avant l'admin pour ne pas être capturée par lui.
    path(f"{settings.ADMIN_URL}securite/", include("apps.comptes.urls_deux_facteurs")),
    path(f"{settings.ADMIN_URL}tableau-de-bord/", admin.site.admin_view(dashboard), name="tableau_de_bord"),
    path(settings.ADMIN_URL, admin.site.urls),
    path("health/", healthcheck, name="healthcheck"),
    path("entreprise/", include("apps.backoffice.urls")),
    path("fournisseur/", include("apps.sourcing.urls")),
    path("gestionnaire/", include("apps.gestionnaire.urls")),
    # Ancienne adresse de l'espace (favoris, liens déjà envoyés) : renvoi vers le tableau de bord.
    re_path(r"^fournisseuse/", RedirectView.as_view(pattern_name="manager:dashboard", permanent=True)),
    path("paiement/", include("apps.paiements.urls")),
    path("api/v1/", include("apps.api.urls")),
    path("", include("apps.comptes.urls")),
    path("", include("apps.commandes.urls")),
    path("", include("apps.reclamations.urls")),
    path("", include("apps.notifications.urls")),
    path("", include("apps.catalogue.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
