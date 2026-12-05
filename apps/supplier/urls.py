from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

app_name = "supplier"

urlpatterns = [
    path("login/", views.SupplierLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(next_page="supplier:login"), name="logout"),
    path("", views.dashboard, name="dashboard"),
    path("products/new/", views.product_form, name="new"),
    path("products/import/", views.import_excel, name="import"),
    path("products/import/template.xlsx", views.excel_template, name="template"),
    path("products/<int:pk>/", views.product_detail, name="detail"),
    path("products/<int:pk>/edit/", views.product_form, name="edit"),
    path("products/<int:pk>/stock/", views.update_stock, name="stock"),
    path("products/<int:pk>/out-of-stock/", views.report_out_of_stock, name="out_of_stock"),
    path("products/<int:pk>/photos/<int:image_id>/delete/", views.delete_photo, name="delete_photo"),
]
