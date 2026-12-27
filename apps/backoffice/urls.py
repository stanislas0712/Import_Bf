from django.urls import path

from . import devis, espace, fiches, parametres

app_name = "company"

urlpatterns = [
    path("", espace.dashboard, name="dashboard"),
    path("utilisateurs/", espace.users, name="users"),
    path("utilisateurs/nouveau/", espace.user_create, name="user_create"),
    path("utilisateurs/<int:pk>/", espace.user_detail, name="user"),
    path("journal/", espace.audit_log, name="audit"),
    path("devis/", devis.quotations, name="quotations"),
    path("devis/<str:number>/", devis.quotation_detail, name="quotation"),
    path("devis/<str:number>/action/", devis.quotation_action, name="quotation_action"),
    path("prix/", parametres.settings_page, name="pricing"),
    path("prix/simulation/", parametres.simulation, name="simulation"),
    path("propositions/", fiches.proposals, name="proposals"),
    path("propositions/<int:pk>/", fiches.proposal_detail, name="proposal"),
    path("fiches/", fiches.products, name="products"),
    path("fiches/<int:pk>/", fiches.product_detail, name="product"),
    path("fiches/<int:pk>/statut/", fiches.product_status, name="product_status"),
    path("fiches/<int:pk>/nouveau-prix/", fiches.pending_price, name="pending_price"),
    path("fiches/<int:pk>/confirmation/", fiches.request_confirmation, name="request_confirmation"),
    path(
        "fiches/<int:pk>/prix-fournisseur/<int:confirmation_id>/",
        fiches.supplier_price,
        name="supplier_price",
    ),
]
