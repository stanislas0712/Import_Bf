from django.urls import path

from . import views

app_name = "api"

urlpatterns = [
    path("categories/", views.CategoryList.as_view(), name="categories"),
    path("produits/", views.ProductList.as_view(), name="products"),
    path("produits/<slug:slug>/", views.ProductDetail.as_view(), name="product"),
    path("commandes/", views.OrderList.as_view(), name="orders"),
    path("commandes/<str:number>/", views.OrderDetail.as_view(), name="order"),
    path("messages/", views.NotificationList.as_view(), name="notifications"),
    path("messages/<int:pk>/lu/", views.notification_read, name="notification_read"),
]
