from django.urls import path

from apps.achats import fournisseur as achats
from apps.expeditions import fournisseur as colis

from . import views

app_name = "supplier"

urlpatterns = [
    path("", views.home, name="home"),
    path("propositions/", views.proposals, name="proposals"),
    path("propositions/nouvelle/", views.proposal_form, name="new"),
    path("propositions/import/", views.import_excel, name="import"),
    path("propositions/import/modele.xlsx", views.excel_template, name="template"),
    path("propositions/<int:pk>/", views.proposal_detail, name="proposal"),
    path("propositions/<int:pk>/modifier/", views.proposal_form, name="edit"),
    path("propositions/<int:pk>/photos/<int:photo_id>/supprimer/", views.delete_photo, name="delete_photo"),
    path("confirmations/", views.confirmations, name="confirmations"),
    path("colis/", colis.parcels, name="parcels"),
    path("colis/nouveau/", colis.parcel_create, name="parcel_create"),
    path("colis/<int:pk>/", colis.parcel_detail, name="parcel"),
    path("colis/<int:pk>/action/", colis.parcel_action, name="parcel_action"),
    path("colis/<int:pk>/photos/<int:photo_id>/", colis.parcel_photo, name="parcel_photo"),
    path("missions/", achats.missions, name="missions"),
    path("missions/<int:pk>/", achats.mission_detail, name="mission"),
    path("missions/<int:pk>/action/", achats.mission_action, name="mission_action"),
    path("missions/<int:pk>/preuves/<int:proof_id>/", achats.proof, name="mission_proof"),
    path("produits/<int:pk>/disponibilite/", views.confirm, name="confirm"),
]
