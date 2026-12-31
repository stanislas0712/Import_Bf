from django.urls import path

from apps.achats import entreprise as achats
from apps.commandes import entreprise as commandes
from apps.expeditions import entreprise as expeditions
from apps.finance import entreprise as finance
from apps.reclamations import entreprise as reclamations

from . import categories, devis, espace, fiches, fonctions, parametres

app_name = "company"

urlpatterns = [
    path("", espace.dashboard, name="dashboard"),
    path("utilisateurs/", espace.users, name="users"),
    path("utilisateurs/nouveau/", espace.user_create, name="user_create"),
    path("utilisateurs/<int:pk>/", espace.user_detail, name="user"),
    path("journal/", espace.audit_log, name="audit"),
    path("fonctions/", fonctions.functions, name="functions"),
    path("commandes/", commandes.orders, name="orders"),
    path("commandes/factures/<str:number>/", commandes.invoice_pdf, name="invoice_pdf"),
    path("commandes/avoirs/<str:number>/", commandes.credit_note_pdf, name="credit_note_pdf"),
    path("commandes/alertes/<int:pk>/", commandes.alert_resolve, name="alert_resolve"),
    path("commandes/<str:number>/", commandes.order_detail, name="order"),
    path("commandes/<str:number>/action/", commandes.order_action, name="order_action"),
    path("devis/", devis.quotations, name="quotations"),
    path("devis/<str:number>/", devis.quotation_detail, name="quotation"),
    path("devis/<str:number>/action/", devis.quotation_action, name="quotation_action"),
    path("missions/", achats.missions, name="missions"),
    path("missions/proposer/", achats.propose, name="propose_missions"),
    path("missions/lots/", achats.batch_action, name="batch_action"),
    path("missions/<int:pk>/", achats.mission_detail, name="mission"),
    path("missions/<int:pk>/action/", achats.mission_action, name="mission_action"),
    path("missions/<int:pk>/lignes/<int:line_id>/", achats.line_action, name="mission_line"),
    path("missions/<int:pk>/preuves/<int:proof_id>/", achats.proof, name="mission_proof"),
    path("expeditions/", expeditions.shipments, name="shipments"),
    path("expeditions/nouvelle/", expeditions.shipment_create, name="shipment_create"),
    path("expeditions/<int:pk>/", expeditions.shipment_detail, name="shipment"),
    path("expeditions/<int:pk>/action/", expeditions.shipment_action, name="shipment_action"),
    path("expeditions/<int:pk>/douane/", expeditions.customs_document, name="customs_document"),
    path("colis/<int:pk>/photos/<int:photo_id>/", expeditions.parcel_photo, name="parcel_photo"),
    path("livraisons/", expeditions.deliveries, name="deliveries"),
    path("livraisons/commande/<str:number>/", expeditions.order_deliveries, name="order_deliveries"),
    path("livraisons/commande/<str:number>/nouvelle/", expeditions.delivery_create, name="delivery_create"),
    path("livraisons/<int:pk>/action/", expeditions.delivery_action, name="delivery_action"),
    path("prix/", parametres.settings_page, name="pricing"),
    path("prix/simulation/", parametres.simulation, name="simulation"),
    path("propositions/", fiches.proposals, name="proposals"),
    path("propositions/<int:pk>/", fiches.proposal_detail, name="proposal"),
    path("categories/", categories.categories, name="categories"),
    path("categories/nouvelle/", categories.category_edit, name="category_create"),
    path("categories/<int:pk>/", categories.category_edit, name="category"),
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
    path("depenses/", finance.expenses, name="finance_expenses"),
    path("depenses/<str:kind>/<int:pk>/", finance.lot_detail, name="finance_lot"),
    path("depenses/<str:kind>/<int:pk>/cloture/", finance.lot_close, name="finance_close"),
    path("depenses/depense/<int:pk>/action/", finance.expense_action, name="finance_expense_action"),
    path("depenses/depense/<int:pk>/justificatif/", finance.expense_proof, name="finance_proof"),
    path("marges/", finance.margins, name="finance_margins"),
    path("reclamations/", reclamations.claims, name="claims"),
    path("avis/", reclamations.reviews, name="reviews"),
    path("reclamations/<str:number>/", reclamations.claim_detail, name="claim"),
    path("reclamations/<str:number>/photos/<int:photo_id>/", reclamations.claim_photo, name="claim_photo"),
    path("remboursements/", reclamations.refunds, name="refunds"),
    path("remboursements/action/", reclamations.refund_action, name="refund_action"),
]
