from django.urls import path

from . import views

app_name = "orders"

urlpatterns = [
    path("panier/", views.cart_view, name="cart"),
    path("panier/ajouter/", views.cart_add, name="cart_add"),
    path("panier/apercu/", views.cart_drawer, name="cart_drawer"),
    path("panier/montant/", views.price_preview, name="price_preview"),
    path("panier/<str:key>/", views.cart_update, name="cart_update"),
    path("commande/", views.checkout, name="checkout"),
    path("compte/commandes/", views.order_list, name="list"),
    path("compte/commandes/<str:number>/", views.order_detail, name="detail"),
    path("compte/commandes/<str:number>/facture.pdf", views.invoice_pdf, name="invoice"),
    path("compte/factures/", views.invoice_list, name="invoices"),
    path("compte/devis/", views.quotation_list, name="quotations"),
    path("compte/devis/<str:number>/", views.quotation_detail, name="quotation"),
    path("compte/avoirs/<str:number>.pdf", views.credit_note_pdf, name="credit_note"),
]
