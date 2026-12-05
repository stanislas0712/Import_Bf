from django.urls import path

from . import deux_facteurs

app_name = "deux_facteurs"

urlpatterns = [
    path("activer/", deux_facteurs.setup, name="activer"),
    path("verifier/", deux_facteurs.verify, name="verifier"),
]
