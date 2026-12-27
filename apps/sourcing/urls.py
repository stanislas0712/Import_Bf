from django.urls import path

from . import views

app_name = "supplier"

urlpatterns = [
    path("", views.home, name="home"),
]
