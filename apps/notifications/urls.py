from django.urls import path

from . import views

app_name = "notifications"

urlpatterns = [
    path("messages/", views.inbox, name="inbox"),
    path("messages/<int:pk>/", views.open_message, name="open"),
    path("messages/tout-lire/", views.read_all, name="read_all"),
]
