from django.conf import settings
from django.urls import path

from . import views

app_name = "payments"


def simulation_enabled() -> bool:
    return settings.DEBUG or getattr(settings, "PAYMENT_ALLOW_SIMULATED", False)


urlpatterns = [
    path("commande/<str:number>/", views.start, name="start"),
    path("notification/<slug:provider>/", views.notify, name="notify"),
    path("<str:reference>/verifier/", views.check_now, name="check"),
    path("<str:reference>/", views.status, name="status"),
]
# Page de paiement simulée : absente des adresses du site hors développement et tests.
if simulation_enabled():
    urlpatterns.insert(2, path("simulation/<str:reference>/", views.simulated, name="simulated"))
