from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def healthcheck(request):
    """Utilisé par Docker/Nginx pour vérifier que l'application répond."""
    return JsonResponse({"status": "ok"})


admin.site.site_header = "Import Chine – Burkina · Back-office"
admin.site.site_title = "Back-office"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", healthcheck, name="healthcheck"),
    path("fournisseuse/", include("apps.supplier.urls")),
    path("", include("apps.accounts.urls")),
    path("", include("apps.orders.urls")),
    path("", include("apps.catalog.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
