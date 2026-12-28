from django.urls import path

from . import views

app_name = "claims"

urlpatterns = [
    path("compte/reclamations/", views.claim_list, name="list"),
    path("compte/commandes/<str:number>/reclamation/", views.claim_new, name="new"),
    path("compte/commandes/<str:number>/ruptures/<int:pk>/", views.stockout_choice, name="stockout_choice"),
    path("compte/commandes/<str:number>/articles/<int:pk>/avis/", views.review_new, name="review_new"),
]
