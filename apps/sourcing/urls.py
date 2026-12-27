from django.urls import path

from apps.achats import fournisseur as achats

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
    path("missions/", achats.missions, name="missions"),
    path("missions/<int:pk>/", achats.mission_detail, name="mission"),
    path("missions/<int:pk>/action/", achats.mission_action, name="mission_action"),
    path("missions/<int:pk>/preuves/<int:proof_id>/", achats.proof, name="mission_proof"),
    path("produits/<int:pk>/disponibilite/", views.confirm, name="confirm"),
]
