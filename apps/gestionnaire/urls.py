from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

app_name = "manager"

urlpatterns = [
    path("connexion/", views.ManagerLoginView.as_view(), name="login"),
    path("deconnexion/", LogoutView.as_view(next_page="manager:login"), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("produits/nouveau/", views.product_form, name="new"),
    path("produits/import/", views.import_excel, name="import"),
    path("produits/import/modele.xlsx", views.excel_template, name="template"),
    path("produits/<int:pk>/", views.product_detail, name="detail"),
    path("produits/<int:pk>/modifier/", views.product_form, name="edit"),
    path("produits/<int:pk>/stock/", views.update_stock, name="stock"),
    path("produits/<int:pk>/rupture/", views.report_out_of_stock, name="out_of_stock"),
    path("produits/<int:pk>/photos/<int:image_id>/supprimer/", views.delete_photo, name="delete_photo"),
]
